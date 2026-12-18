"""
Code Generation - Lambda function (Groq version)

Flow:  curl / Postman (with Cognito JWT)  ->  API Gateway HTTP API (POST /code-generation)  ->  this Lambda
       ->  Groq API (chat completions)  ->  generated code saved to S3

No extra packages needed: the Groq call uses Python's built-in urllib.
"""
import base64
import json
import os
import urllib.error
import urllib.request
from datetime import datetime

import boto3

# ---------- settings (set these as Lambda environment variables) ----------
GROQ_API_KEY = os.environ["GROQ_API_KEY"]                              # your Groq key
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")   # check console.groq.com/docs/models
S3_BUCKET = os.environ["S3_BUCKET"]                                    # your bucket name
# ---------------------------------------------------------------------------

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

s3 = boto3.client("s3")


def generate_code_using_groq(message: str, language: str) -> str:
    """Ask a Groq model to write code. Returns the code, or "" if something failed."""
    prompt = (
        f"Write {language} code for the following instructions: {message}.\n"
        "Reply with only the code. Comments inside the code are fine. No markdown fences."
    )

    payload = {
        "model": GROQ_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 8192,  # upper limit on the reply length (reasoning models use part of it to think)
    }

    request = urllib.request.Request(
        GROQ_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json",
            # Groq can block Python's default user agent, so send our own
            "User-Agent": "lambda-code-generator/1.0",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            result = json.loads(response.read().decode("utf-8"))

        # Groq uses the OpenAI response shape: choices[0].message.content
        code = result["choices"][0]["message"]["content"].strip()
        if code.startswith("```"):  # the model sometimes wraps code in ``` fences - cut them off
            code = code.split("\n", 1)[-1].rsplit("```", 1)[0]
        return code.strip()
    except urllib.error.HTTPError as e:
        # Print Groq's error message (wrong key, wrong model name, rate limit, ...)
        print(f"Groq API error {e.code}: {e.read().decode('utf-8')}")
        return ""
    except Exception as e:
        print(f"Error generating the code: {e}")
        return ""


def save_code_to_s3_bucket(code: str, s3_bucket: str, s3_key: str) -> bool:
    """Upload the code as a file to S3. Returns True if it worked."""
    try:
        s3.put_object(Bucket=s3_bucket, Key=s3_key, Body=code)
        print(f"Code saved to s3://{s3_bucket}/{s3_key}")
        return True
    except Exception as e:
        print(f"Error when saving the code to S3: {e}")
        return False


def lambda_handler(event, context):
    # API Gateway puts the JSON you sent from Postman/curl inside event["body"] as a string
    raw_body = event["body"]
    if event.get("isBase64Encoded"):
        raw_body = base64.b64decode(raw_body).decode("utf-8")
    request = json.loads(raw_body)

    message = request["message"]  # e.g. "implement binary search"
    language = request["key"]     # e.g. "python"  (the language goes in the field "key")
    print(message, language)

    generated_code = generate_code_using_groq(message, language)
    if not generated_code:
        return {"statusCode": 500, "body": json.dumps("Code generation failed - check CloudWatch logs")}

    current_time = datetime.now().strftime("%H%M%S")  # Lambda clock is UTC (IST = UTC + 5:30)
    # pick the file extension from the requested language
    extensions = {"python": "py", "go": "go", "java": "java", "javascript": "js"}
    ext = extensions.get(language.lower(), "txt")
    s3_key = f"code-output/{current_time}.{ext}"

    if not save_code_to_s3_bucket(generated_code, S3_BUCKET, s3_key):
        return {"statusCode": 500, "body": json.dumps("Saving to S3 failed - check CloudWatch logs")}

    return {
        "statusCode": 200,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps({
            "message": "Code generation complete",
            "s3_path": f"s3://{S3_BUCKET}/{s3_key}",
            "code": generated_code,
        }),
    }
