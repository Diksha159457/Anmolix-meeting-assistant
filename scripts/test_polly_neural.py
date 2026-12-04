
import os
import time
import boto3
from dotenv import load_dotenv

load_dotenv()

client = boto3.client(
    "polly",
    region_name=os.getenv("POLLY_REGION", "ap-south-1"),
    aws_access_key_id=os.getenv("POLLY_AWS_ACCESS_KEY_ID"),
    aws_secret_access_key=os.getenv("POLLY_AWS_SECRET_ACCESS_KEY"),
)

voices = [
    ("Gregory", "en-US"),
    ("Matthew", "en-US"),
    ("Joanna", "en-US"),
    ("Kajal", "hi-IN"),
]

for voice_id, language_code in voices:
    print(f"\nTesting {voice_id} ({language_code})")

    try:
        start = time.perf_counter()

        response = client.synthesize_speech(
            Text="Hello, this is a live meeting assistant test.",
            VoiceId=voice_id,
            LanguageCode=language_code,
            Engine="neural",
            OutputFormat="mp3",
        )

        audio = response["AudioStream"].read()
        elapsed = time.perf_counter() - start

        print("SUCCESS")
        print("Latency:", round(elapsed * 1000), "ms")
        print("Audio bytes:", len(audio))

    except Exception as error:
        print("FAILED:", type(error).__name__, str(error))
