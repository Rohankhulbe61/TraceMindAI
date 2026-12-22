"""Run the transcription queue on a persistent worker with FFmpeg and model access."""
import logging
import signal
import threading

from app.database import SessionLocal, ensure_runtime_initialized
from app.services.transcription_service import process_one


def main():
    logging.basicConfig(level=logging.INFO)
    stopped = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopped.set())
    ensure_runtime_initialized()
    while not stopped.is_set():
        try:
            if process_one(SessionLocal):
                continue
        except Exception:
            logging.exception("Transcription queue polling failed")
        stopped.wait(3)


if __name__ == "__main__":
    main()
