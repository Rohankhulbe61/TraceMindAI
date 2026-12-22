"""Make one small live Sarvam call."""
from app.services.sarvam_service import complete

if __name__ == "__main__":
    print(complete([{"role": "user", "content": "Reply with a short greeting."}], max_tokens=32))
