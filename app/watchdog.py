"""Монитор задержек event loop.

Бот и Mini App работают в ОДНОМ asyncio-цикле. Если какой-то код надолго займёт цикл
(тяжёлая синхронная операция, блокирующее чтение файла, VACUUM и т.п.), всё приложение
«подвисает» сразу для всех. Этот монитор помогает найти виновника БЕЗ доступа к серверу.

Как работает:
  • в самом цикле крутится лёгкая задача-«пульс», которая каждые `poll` секунд
    обновляет метку времени;
  • в ОТДЕЛЬНОМ потоке (он не зависит от цикла) проверяем, давно ли был пульс;
    если цикл молчит дольше порога — значит, он прямо сейчас чем-то занят, и мы
    снимаем стек главного потока (где крутится цикл) → видно точную строку, что застопорила.

Запись идёт в журнал: journalctl -u testroom | grep watchdog
"""
import asyncio
import logging
import sys
import threading
import time
import traceback

log = logging.getLogger("watchdog")


class LoopWatchdog:
    def __init__(self, stall_ms: int = 500, poll: float = 0.2):
        self._stall = max(0.05, stall_ms / 1000.0)  # порог зависания, сек
        self._poll = poll
        self._beat = time.monotonic()
        self._loop_tid: int | None = None  # id потока, где крутится цикл
        self._stop = threading.Event()
        self._reported = False  # чтобы не спамить во время одного зависания
        self._worst = 0.0

    async def _heartbeat(self) -> None:
        self._loop_tid = threading.get_ident()
        try:
            while True:
                self._beat = time.monotonic()
                await asyncio.sleep(self._poll)
        except asyncio.CancelledError:
            pass
        finally:
            self._stop.set()

    def _watch(self) -> None:
        while not self._stop.wait(self._poll):
            lag = time.monotonic() - self._beat
            if lag > self._stall:
                self._worst = max(self._worst, lag)
                if not self._reported:
                    self._reported = True
                    self._dump(lag)
            elif self._reported:
                # цикл снова живой — сообщим, насколько в итоге подвисал, и готовы ловить дальше
                log.warning("Event loop отвис (максимум подвисания ≈ %.2f с).", self._worst)
                self._reported = False
                self._worst = 0.0

    def _dump(self, lag: float) -> None:
        frame = sys._current_frames().get(self._loop_tid or -1)
        if frame is None:
            log.warning("Event loop завис на ≈ %.2f с (стек недоступен).", lag)
            return
        stack = "".join(traceback.format_stack(frame))
        log.warning("Event loop завис на ≈ %.2f с. Цикл застрял здесь:\n%s", lag, stack)

    def start(self) -> asyncio.Task:
        """Запускает поток-наблюдатель и задачу-пульс. Вернёт задачу-пульс (её отменяют при остановке)."""
        threading.Thread(target=self._watch, name="loop-watchdog", daemon=True).start()
        return asyncio.create_task(self._heartbeat(), name="watchdog")
