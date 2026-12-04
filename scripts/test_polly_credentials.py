
import os
import time
import boto3
from dotenv import load_dotenv
from botocore.exceptions import ClientError, BotoCoreError

# Load credentials from project .env
load_dotenv()

access_key = os.getenv("POLLY_AWS_ACCESS_KEY_ID")
secret_key = os.getenv("POLLY_AWS_SECRET_ACCESS_KEY")
region = os.getenv("POLLY_REGION") or os.getenv("AWS_DEFAULT_REGION")

print("Checking Polly configuration...")
print("Access key present:", bool(access_key))
print("Secret key present:", bool(secret_key))
print("Region:", region or "MISSING")

if not access_key or not secret_key or not region:
    raise SystemExit("Missing Polly credentials or region in .env")

try:
    polly = boto3.client(
        "polly",
        region_name=region,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key
    )

    # Test 1: Polly connectivity
    start = time.perf_counter()

    voices = polly.describe_voices(
        Engine="standard"
    )

    api_time = time.perf_counter() - start

    print("\nPOLLY CONNECTION: SUCCESS")
    print("Available standard voices:", len(voices["Voices"]))
    print("Describe voices latency:", round(api_time * 1000), "ms")

    # Test 2: Speech synthesis
    voice = next(
        (v for v in voices["Voices"] if v["Id"] == "Aditi"),
        voices["Voices"][0] if voices["Voices"] else None
    )

    if not voice:
        raise RuntimeError("No Polly voices returned")

    start = time.perf_counter()

    response = polly.synthesize_speech(
        Text="Hello, this is a test of the Anmolix meeting assistant.",
        VoiceId=voice["Id"],
        OutputFormat="mp3",
        Engine="standard"
    )

    api_time = time.perf_counter() - start

    audio_start = time.perf_counter()
    audio = response["AudioStream"].read()
    audio_time = time.perf_counter() - audio_start

    with open("/tmp/anmolix_polly_test.mp3", "wb") as f:
        f.write(audio)

    print("\nSPEECH SYNTHESIS: SUCCESS")
    print("Voice:", voice["Id"])
    print("Synthesis API latency:", round(api_time * 1000), "ms")
    print("Audio read latency:", round(audio_time * 1000), "ms")
    print("Audio size:", len(audio), "bytes")
    print("Saved: /tmp/anmolix_polly_test.mp3")

except (ClientError, BotoCoreError) as e:
    print("\nAWS ERROR:", type(e).__name__)
    print(str(e))

except Exception as e:
    print("\nTEST ERROR:", type(e).__name__)
    print(str(e))
