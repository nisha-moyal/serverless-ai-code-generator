# Groq Code Generation API

A serverless API on AWS that turns a plain-English request into code.

An authenticated user sends a request like *"implement binary search"* with a language.
An AWS Lambda function asks an LLM hosted on **Groq** to write the code, saves it as a file in
**Amazon S3**, and returns the code in the API response. The API is protected with
**Amazon Cognito** JWT authentication and **API Gateway throttling**, and every run is logged
in **Amazon CloudWatch**.

---

## Architecture

```mermaid
flowchart LR
    subgraph Client["Client (local machine)"]
        U["curl / Postman"]
    end

    subgraph AWS["AWS (us-west-2, Oregon)"]
        C["Amazon Cognito<br/>User Pool"]
        G["API Gateway (HTTP API)<br/>POST /code-generation<br/>JWT authorizer + throttling<br/>stage: dev"]
        L["AWS Lambda<br/>groq-code-generation<br/>(Python)"]
        S[("Amazon S3<br/>code-output/")]
        W["Amazon CloudWatch<br/>Logs"]
        R["IAM execution role"]
    end

    Q["Groq API<br/>openai/gpt-oss-120b"]

    U -- "sign in" --> C
    C -- "ID token (JWT)" --> U
    U -- "request + Bearer token" --> G
    G -- "invoke" --> L
    L -- "HTTPS chat completions" --> Q
    Q -- "generated code" --> L
    L -- "put_object" --> S
    L -. "logs" .-> W
    R -. "permissions" .-> L
    G -- "code + S3 path" --> U
```

### Components

| Component | Role in the project |
|---|---|
| **Amazon Cognito User Pool** | Stores the API users and issues JWT tokens when they sign in. |
| **API Gateway (HTTP API)** | Public HTTPS endpoint `POST /code-generation`. Checks the JWT, applies throttling, and invokes Lambda. |
| **AWS Lambda** | Reads the request, calls Groq, saves the code to S3, and returns the result. |
| **Groq API** | Hosts the LLM (`openai/gpt-oss-120b`) that writes the code. Called over HTTPS with an API key. |
| **Amazon S3** | Stores every generated file under `code-output/`. |
| **Amazon CloudWatch Logs** | Captures the Lambda's `print` output for each run, for debugging. |
| **IAM execution role** | Gives Lambda permission to write to S3 and to CloudWatch Logs. |

---

## Request flow

```mermaid
sequenceDiagram
    autonumber
    actor User as User (curl)
    participant Cognito as Cognito User Pool
    participant APIGW as API Gateway (HTTP API)
    participant Lambda as Lambda (Python)
    participant Groq as Groq API
    participant S3 as Amazon S3
    participant CW as CloudWatch Logs

    User->>Cognito: InitiateAuth (email + password)
    Cognito-->>User: ID token (JWT, valid 1 hour)

    User->>APIGW: POST /dev/code-generation<br/>Authorization: Bearer token<br/>body: key + message

    alt Token missing or invalid
        APIGW-->>User: 401 Unauthorized
    else Too many requests
        APIGW-->>User: 429 Too Many Requests
    else Token valid and within limit
        APIGW->>Lambda: invoke with event (body as JSON string)
        Lambda->>CW: log request
        Lambda->>Groq: POST /openai/v1/chat/completions
        Groq-->>Lambda: generated code
        Lambda->>S3: put_object code-output/HHMMSS.ext
        Lambda->>CW: log S3 path
        Lambda-->>APIGW: 200: message, s3_path, code
        APIGW-->>User: 200: message, s3_path, code
    end
```

**Step by step**

1. The user signs in to the Cognito user pool and receives an **ID token** (a JWT).
2. The user calls `POST /dev/code-generation` with the token in the `Authorization` header.
3. API Gateway's **JWT authorizer** checks the token's issuer (the user pool) and audience
   (the app client ID). A missing or invalid token gets **401**.
4. **Stage throttling** (rate 1 request/second, burst 2) blocks request spikes with **429**,
   before Lambda or Groq are called.
5. Lambda reads `key` (the language) and `message` (the instruction) from the request body
   and builds a prompt.
6. Lambda calls Groq's OpenAI-compatible **chat completions** endpoint.
7. Lambda strips any markdown fences from the reply and saves the code to S3 as
   `code-output/<HHMMSS>.<ext>`, picking the extension from the language
   (`.py`, `.go`, `.java`, `.js`).
8. Lambda returns the generated code and its S3 path. Every step is logged to CloudWatch.

### Why Groq instead of Amazon Bedrock?

Groq's API is a plain HTTPS call, so the Lambda can use any model hosted on Groq without
Bedrock access. The call uses Python's built-in `urllib`, so the function needs **no extra
packages or Lambda layers**.

---

## Project structure

```
.
├── lambda_function.py        # Lambda handler: Groq call + S3 upload + response
├── events/test-event.json    # Test event for the Lambda console
├── iam/s3-put-policy.json    # Least-privilege S3 policy (optional, see Step 3)
└── README.md
```

---

## Setup guide

All regional resources are created in **US West (Oregon) us-west-2**. Before each step,
check the region name at the top right of the console. S3 and IAM show **Global**,
which is normal.

### Prerequisites

- An AWS account
- A Groq API key from [console.groq.com](https://console.groq.com)
- A terminal with `curl` (macOS / Linux)

### Step 1: Create the S3 bucket

1. **S3 → Create bucket.**
2. AWS Region: `US West (Oregon) us-west-2`. Bucket type: **General purpose**.
3. Bucket name: a unique lowercase name, for example `<your-name>-codegen-groq-01`.
4. Keep **Block all public access** on. Leave everything else as it is → **Create bucket**.

### Step 2: Create the Lambda function

1. **Lambda → Create function** → **Author from scratch**.
2. Function name: `groq-code-generation`.
3. Runtime: the latest **Python** version (the default is Node.js, so change it).
4. Permissions: leave as is. Lambda creates a new execution role.
5. **Create function.**

### Step 3: Give the function permission to use S3 and CloudWatch Logs

1. Function page → **Configuration → Permissions** → click the **execution role** name.
   IAM opens in a new tab.
2. **Add permissions → Attach policies** and attach:
   - `AmazonS3FullAccess`
   - `AWSLambdaBasicExecutionRole` (pick the one whose type is **AWS managed**)

> **Least privilege:** `AmazonS3FullAccess` allows access to every bucket. For a tighter
> setup, use the inline policy in `iam/s3-put-policy.json` instead, which allows only
> `s3:PutObject` on `code-output/` in your bucket.
>
> No Bedrock permission is needed, because the model is called on Groq.

### Step 4: Add the code and configuration

1. **Code** tab → paste `lambda_function.py` → **Deploy**.
2. **Configuration → Environment variables → Edit** and add:

   | Key | Value |
   |---|---|
   | `GROQ_API_KEY` | your Groq API key |
   | `S3_BUCKET` | your bucket name |
   | `GROQ_MODEL` | `openai/gpt-oss-120b` (optional; this is the default) |

3. **Configuration → General configuration → Edit** → Timeout: **1 min 0 sec**.
   Leave memory at 128 MB → **Save**.

### Step 5: Test the function inside Lambda

1. **Test** tab → **Create new event** → name it `codegen-test`.
2. Paste the contents of `events/test-event.json`:

   ```json
   {
     "body": "{\"key\": \"python\", \"message\": \"implement binary search\"}"
   }
   ```

   `body` is a **string** containing JSON, which is how API Gateway delivers requests.
3. Click **Test**. Expect **Executing function: succeeded** and a new file in the bucket.

### Step 6: Create the HTTP API and route

1. **API Gateway → Create API → HTTP API → Build.**
2. API name: `groq-codegen-api`. Don't add an integration yet → **Review and create → Create**.
3. **Routes → Create**: method **POST**, path `/code-generation` → **Create**.
4. Click **POST** under `/code-generation` → **Attach integration → Create and attach an integration**:
   - Integration type: **Lambda function**
   - Region: `us-west-2`, function: `groq-code-generation`
   - Keep **Grant API Gateway permission to invoke your Lambda function** on → **Create**.

### Step 7: Create the `dev` stage and deploy

1. **Stages → Create** → name `dev` → keep **automatic deployment off** → **Create**.
2. **Deploy** (top right) → stage `dev` → **Deploy**.
3. Copy the **Invoke URL**, for example
   `https://<api-id>.execute-api.us-west-2.amazonaws.com/dev`.

> With automatic deployment off, changes to the API go live only after you click **Deploy**.
> Forgetting this is the most common cause of "Not Found" errors.
> Code changes in Lambda do **not** need an API redeploy.

### Step 8: Create the Cognito user pool

1. **Cognito → User pools → Create user pool.** (Not "Grant app access to AWS services",
   which creates an identity pool.)
2. Application type: **Single-page application (SPA)**. Name: `groq-codegen-client`.
3. Sign-in identifier: **Email**. Turn on **self-registration** → **Create user directory**.
4. Note the **User pool ID** (for example `us-west-2_XXXXXXXXX`).
5. **App clients** → `groq-codegen-client` → note the **Client ID** → **Edit** →
   tick **ALLOW_USER_PASSWORD_AUTH** → **Save changes**.

### Step 9: Add the JWT authorizer

1. API Gateway → `groq-codegen-api` → **Authorization → Manage authorizers → Create**.
2. Type: **JWT**, and fill in:

   | Field | Value |
   |---|---|
   | Name | `cognito-jwt` |
   | Identity source | `$request.header.Authorization` |
   | Issuer URL | `https://cognito-idp.us-west-2.amazonaws.com/<user-pool-id>` |
   | Audience | `<client-id>` |

3. **Attach authorizers to routes** → `POST /code-generation` → select `cognito-jwt` → **Attach**.

### Step 10: Add throttling

1. **Protect → Throttling** → stage `dev` → **Default route throttling → Edit**.
2. Rate limit: `1`, Burst limit: `2` → **Save**.
3. **Deploy** → stage `dev`.

---

## Usage

Replace `<client-id>`, `<api-id>`, the email and the password with your own values.

### 1. Create a user (one time)

```bash
curl -X POST "https://cognito-idp.us-west-2.amazonaws.com/" \
  -H "Content-Type: application/x-amz-json-1.1" \
  -H "X-Amz-Target: AWSCognitoIdentityProviderService.SignUp" \
  -d '{"ClientId":"<client-id>","Username":"you@example.com","Password":"<password>","UserAttributes":[{"Name":"email","Value":"you@example.com"}]}'
```

Then confirm the user in the console: **Cognito → Users → select the user → Actions →
Confirm account.**

### 2. Sign in and get a token

```bash
curl -X POST "https://cognito-idp.us-west-2.amazonaws.com/" \
  -H "Content-Type: application/x-amz-json-1.1" \
  -H "X-Amz-Target: AWSCognitoIdentityProviderService.InitiateAuth" \
  -d '{"AuthFlow":"USER_PASSWORD_AUTH","ClientId":"<client-id>","AuthParameters":{"USERNAME":"you@example.com","PASSWORD":"<password>"}}'
```

Copy `AuthenticationResult.IdToken` from the response. It is valid for 1 hour.

### 3. Generate code

```bash
curl -X POST "https://<api-id>.execute-api.us-west-2.amazonaws.com/dev/code-generation" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <IdToken>" \
  -d '{"key": "python", "message": "implement binary search"}'
```

**Request body**

| Field | Meaning | Example |
|---|---|---|
| `key` | Programming language | `python`, `go`, `java`, `javascript` |
| `message` | What the code should do | `implement binary search` |

**Response**

```json
{
  "message": "Code generation complete",
  "s3_path": "s3://<bucket>/code-output/183512.py",
  "code": "def binary_search(arr, target):\n    ..."
}
```

To print only the code, add `| jq -r '.code'` to the end of the command.

### 4. Open the generated file

**S3 → your bucket → `code-output/`** → select the newest file → **Open** or **Download**.
File names are the UTC time of the run (`HHMMSS`). Add 5:30 for IST, so `034049` is 09:10:49 IST.

To run generated Go code locally:

```bash
mkdir codegen-test && cd codegen-test
mv ~/Downloads/<file>.go main.go
go mod init codegen-test && go mod tidy
go run main.go
```

### 5. Test throttling

Send 6 requests at the same time. Some return `200`, the rest return `429`:

```bash
TOKEN="<IdToken>"
for i in {1..6}; do
  curl -s -o /dev/null -w "Request $i: %{http_code}\n" \
    -X POST "https://<api-id>.execute-api.us-west-2.amazonaws.com/dev/code-generation" \
    -H "Content-Type: application/json" \
    -H "Authorization: Bearer $TOKEN" \
    -d '{"key": "python", "message": "print hello world"}' &
done
wait
```

Throttling is approximate, so slightly more than 2 requests may succeed.

---

## Security

| Protection | How |
|---|---|
| **Authentication** | Cognito JWT authorizer. Requests without a valid token get `401`. |
| **Rate limiting** | Stage throttling (rate 1/s, burst 2). Extra requests get `429` before Lambda or Groq run. |
| **Private storage** | S3 bucket with **Block all public access** on. |
| **Secrets** | The Groq API key is stored in a Lambda environment variable, never in the code or the repo. |

---

## Troubleshooting

Logs: **Lambda → Monitor → View CloudWatch logs** → open the newest log stream and read
from `START` to `REPORT`.

| Symptom | Likely cause |
|---|---|
| `401 Unauthorized` | Token missing, expired (after 1 hour), the AccessToken used instead of the **IdToken**, or `Bearer ` missing |
| `429 Too Many Requests` | Throttling. Wait a second and retry. |
| `404 Not Found` | The API wasn't redeployed to `dev`, or the path/method is wrong |
| `500` "Code generation failed" | Groq error (wrong key, wrong model name, rate limit). The full Groq message is in CloudWatch. |
| `500` "Saving to S3 failed" | Wrong `S3_BUCKET` value or missing S3 permission on the role |
| Lambda `Task timed out` | Timeout still at 3 seconds. Set it to 1 minute. |
| `USER_PASSWORD_AUTH flow not enabled` | Enable it on the Cognito app client (Step 8) |
| `User is not confirmed` | Confirm the user in the Cognito console |

---

## Cost

Everything fits in the AWS free tier at this scale. Groq usage is billed separately by Groq
and its free tier is enough for testing. Setting an **AWS Budgets** alert (for example $1)
is recommended.

## Cleanup

Delete these when you are done:

1. API Gateway: `groq-codegen-api`
2. Lambda: `groq-code-generation`
3. S3: empty the bucket, then delete it
4. CloudWatch: log group `/aws/lambda/groq-code-generation`
5. IAM: the Lambda execution role
6. Cognito: the user pool
7. Groq: delete or rotate the API key

## Possible improvements

- Store the Groq key in **AWS Secrets Manager** instead of an environment variable.
- Ask the model for a descriptive file name (for example `binary_search.py`) instead of a timestamp.
- Add a frontend that uses Cognito's hosted login page.
- Define the whole stack as infrastructure as code (AWS SAM, CDK or Terraform).

## Tech stack

Python · AWS Lambda · Amazon API Gateway (HTTP API) · Amazon Cognito · Amazon S3 ·
Amazon CloudWatch · AWS IAM · Groq API (`openai/gpt-oss-120b`)

## Acknowledgments

Based on the AWS Bedrock code generation exercise from Shivank Agrawal's AWS Bedrock
hands-on series, adapted to use the Groq API and extended with Cognito JWT authentication,
throttling, and code in the API response.
