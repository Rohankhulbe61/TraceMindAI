# Audio and video transcription

Open **Transcription** in the authenticated workspace and select an investigation. Upload an audio or video file, choose automatic language detection or English/Hindi, and optionally request word timestamps. Jobs run in the background. Select a recording to play it, jump to a segment, edit text or speaker labels, search, and export the saved transcript as TXT, PDF, DOCX, SRT, VTT, or JSON.

Faster-Whisper transcribes in the spoken language with the multilingual model. Language detection and recognition can be imperfect, particularly for short recordings and code switching. Review the source audio and transcript before relying on the text. Speaker labels from optional diarization identify speaker clusters, not real-world identities. Editing text clears that segment's word alignment.

## Installation

Install FFmpeg and FFprobe on the worker's PATH, then install `pip install -r requirements-transcription.txt` from `backend`. The Azure Dockerfile includes these dependencies. The first job downloads the configured model from Hugging Face unless it is already cached. Provide a writable model cache and sufficient CPU, memory, and temporary disk space. CPU with int8 is the default.

Environment settings use the `TRACEMIND_` prefix.

| Setting | Default |
| --- | --- |
| `TRANSCRIPTION_MAX_MB` | 100, further limited by workspace upload quotas |
| `TRANSCRIPTION_MAX_SECONDS` | 3600 |
| `TRANSCRIPTION_MODEL` | small |
| `TRANSCRIPTION_DEVICE` | cpu |
| `TRANSCRIPTION_COMPUTE_TYPE` | int8 |
| `TRANSCRIPTION_WORKER_ENABLED` | true on persistent API hosts |
| `TRANSCRIPTION_DIARIZATION_TOKEN` | unset |

For optional speaker diarization, accept the Hugging Face terms for the pyannote speaker-diarization-community-1 model, install `requirements-diarization.txt` on the worker, and set the token on both API and worker. The Docker build supports `INSTALL_DIARIZATION=true`. Keep tokens server-side.

The API container starts a polling worker on persistent hosts. Serverless API deployments need a separate persistent worker running `python -m app.services.transcription_worker` with the same database and private Supabase storage. Local storage requires a shared persistent volume when API and worker run separately. Vercel Blob is not used for transcription media. Uploads and media downloads are authenticated and scoped to the investigation owner.

Original recordings and generated video previews are retained until the recording or investigation is deleted. Temporary decoded audio is removed after processing. Browser video previews are converted to H.264/AAC MP4 and capped at 200 MB. If conversion fails or storage capacity is exceeded, the original remains downloadable. Configure `TRACEMIND_TRANSCRIPTION_PDF_FONT` to a Unicode TrueType font if the system does not provide Noto Sans Devanagari or Nirmala.

## Verification

Run `python -m pytest tests/test_transcriptions.py` from `backend`. The FFmpeg integration test runs when FFmpeg and FFprobe are installed. The API tests use a deterministic test engine and isolated SQLite storage. Real recognition additionally requires the model and its dependencies.
