from app.config import get_settings
from app.job_runner import run_selected_job
from celery import Celery  # type: ignore[import-untyped]

settings = get_settings()
celery_app = Celery(
    "vocal_score_transcription",
    broker=settings.broker_url,
    backend=settings.result_backend,
)
celery_app.conf.update(
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_track_started=True,
)


@celery_app.task(name="transcription.run", bind=True, max_retries=2)  # type: ignore[untyped-decorator]
def run_transcription_job(self: object, job_id: str) -> None:
    run_selected_job(job_id)


@celery_app.task(name="transcription.align_lyrics")  # type: ignore[untyped-decorator]
def run_lyrics_alignment(audio_object_key: str, raw_text: str) -> dict[str, object]:
    from app.storage import resolve_data_path

    from vss_worker.lyrics_asr import align_lyrics_audio

    audio_path = resolve_data_path(settings, audio_object_key)
    return align_lyrics_audio(audio_path, raw_text)
