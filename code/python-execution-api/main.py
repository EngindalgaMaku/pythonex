from fastapi import FastAPI, Depends, HTTPException, Security, BackgroundTasks, Request
from fastapi.security.api_key import APIKeyHeader
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import docker
import uuid
import os
import time
import tempfile
from typing import Optional, List, Tuple
import logging
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler()]
)
logger = logging.getLogger("code-execution-api")

app = FastAPI(title="Code Execution API")

# CORS settings - only allow requests from pylearn.net
ALLOWED_ORIGINS = ["https://pylearn.net"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["POST", "GET"],
    allow_headers=["Content-Type", "X-API-Key"],
)

# Security settings
API_KEY = os.getenv("API_KEY", "your-default-api-key")
api_key_header = APIKeyHeader(name="X-API-Key")

# Docker client
try:
    client = docker.from_env()
except Exception as e:
    logger.error(f"Docker client init error: {e}")
    client = None


class TestCase(BaseModel):
    input: Optional[str] = None
    expected_output: Optional[str] = None
    code: Optional[str] = None


class CodeRequest(BaseModel):
    code: str
    language: str = "python"
    input_data: Optional[str] = None
    test_cases: Optional[List[TestCase]] = None
    timeout: int = 5  # seconds


class TestResult(BaseModel):
    passed: bool
    message: str
    input: Optional[str] = None
    expected_output: Optional[str] = None


class CodeResponse(BaseModel):
    output: str
    error: str
    execution_time: float
    test_results: Optional[List[TestResult]] = None


def get_api_key(api_key: str = Security(api_key_header)):
    if api_key != API_KEY:
        raise HTTPException(status_code=403, detail="Invalid API key")
    return api_key


def cleanup_container(container_name: str):
    """Background task to ensure container is removed"""
    try:
        container = client.containers.get(container_name)
        container.remove(force=True)
        logger.info(f"Container {container_name} removed successfully")
    except Exception as e:
        logger.error(f"Error removing container {container_name}: {str(e)}")


def run_container_with_code(
    code_text: str,
    input_text: Optional[str],
    timeout_seconds: int,
    name_suffix: str,
) -> Tuple[str, str, float]:
    """Run python code inside an isolated docker container and return (stdout, stderr, exec_time)."""
    if client is None:
        raise RuntimeError("Docker client is not initialized")

    start_time = time.time()

    code_id = str(uuid.uuid4())[:8]
    container_name = f"code_exec_{name_suffix}_{code_id}"
    code_file = f"{code_id}.py"
    input_file = f"{code_id}_input.txt"

    with tempfile.TemporaryDirectory() as temp_dir:
        code_path = os.path.join(temp_dir, code_file)
        with open(code_path, "w", encoding="utf-8") as f:
            f.write(code_text)

        input_path = None
        if input_text:
            input_path = os.path.join(temp_dir, input_file)
            with open(input_path, "w", encoding="utf-8") as f:
                f.write(input_text)

        volumes = {
            code_path: {"bind": f"/app/{code_file}", "mode": "ro"},
        }
        if input_path:
            volumes[input_path] = {"bind": f"/app/{input_file}", "mode": "ro"}

        # Prepare command via sh to support stdin redirection when input is provided
        if input_path:
            command = f"sh -lc 'python /app/{code_file} < /app/{input_file}'"
        else:
            command = f"python /app/{code_file}"

        container = client.containers.run(
            "python:3.9-slim",
            command=command,
            volumes=volumes,
            working_dir="/app",
            name=container_name,
            detach=True,
            mem_limit="128m",
            cpu_period=100000,
            cpu_quota=25000,  # ~25% CPU limit
            network_mode="none",
            cap_drop=["ALL"],
            security_opt=["no-new-privileges"],
            read_only=True,
            pids_limit=64,
            user="65534:65534",  # nobody
            environment={"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"},
            tmpfs={"/tmp": ""},
        )

        try:
            # Wait for completion with timeout
            result = container.wait(timeout=timeout_seconds)
            exec_time = time.time() - start_time

            stdout = container.logs(stdout=True, stderr=False).decode("utf-8", errors="replace")
            stderr = container.logs(stdout=False, stderr=True).decode("utf-8", errors="replace")

            return stdout, stderr, exec_time
        except Exception as e:
            try:
                container.kill()
            except Exception:
                pass
            raise RuntimeError(f"Execution timed out or failed: {e}")
        finally:
            try:
                container.remove(force=True)
            except Exception:
                pass


@app.post("/execute", response_model=CodeResponse)
async def execute_code(
    request: CodeRequest,
    req: Request,
    api_key: str = Depends(get_api_key)
):
    # Verify request origin
    origin = req.headers.get("origin")
    if origin not in ALLOWED_ORIGINS:
        raise HTTPException(status_code=403, detail="Access denied: Invalid origin")

    if request.language.lower() != "python":
        raise HTTPException(status_code=400, detail="Only Python is supported at the moment")

    # First, run the base code once (optional input_data)
    try:
        base_stdout, base_stderr, exec_time = run_container_with_code(
            code_text=request.code,
            input_text=request.input_data,
            timeout_seconds=request.timeout,
            name_suffix="base"
        )
    except Exception as e:
        logger.error(f"Error during base execution: {e}")
        return CodeResponse(
            output="",
            error=str(e),
            execution_time=0.0,
            test_results=None,
        )

    test_results: Optional[List[TestResult]] = None

    # If test cases provided, run each in isolation
    if request.test_cases:
        test_results = []
        for idx, test in enumerate(request.test_cases, start=1):
            # Build test-specific code: base code + test.code (if provided)
            combined_code = request.code
            test_input_for_stdin: Optional[str] = None

            if test.code:
                combined_code = f"{request.code}\n\n{test.code}"
            elif test.input:
                # If no test.code, but test.input provided, treat it as STDIN
                test_input_for_stdin = test.input

            try:
                t_stdout, t_stderr, _ = run_container_with_code(
                    code_text=combined_code,
                    input_text=test_input_for_stdin,
                    timeout_seconds=request.timeout,
                    name_suffix=f"test{idx}"
                )

                expected = test.expected_output or ""
                passed = False

                if expected:
                    if expected in t_stdout and not t_stderr:
                        passed = True
                    # If expected mentions Error and we have stderr, consider passed
                    if "Error" in expected and t_stderr:
                        passed = True
                else:
                    # No explicit expectation: pass if no stderr
                    passed = (t_stderr.strip() == "")

                message = (
                    f"✅ Test passed: {test.input or '(no input)'} -> Expected: {expected or '(expected output)'}"
                    if passed
                    else f"❌ Test failed: {test.input or '(no input)'} -> Expected: {expected or '(expected output)'}"
                )

                test_results.append(
                    TestResult(
                        passed=passed,
                        message=message,
                        input=test.input,
                        expected_output=test.expected_output,
                    )
                )
            except Exception as e:
                test_results.append(
                    TestResult(
                        passed=False,
                        message=f"❌ Test error: {str(e)}",
                        input=test.input,
                        expected_output=test.expected_output,
                    )
                )

    return CodeResponse(
        output=base_stdout,
        error=base_stderr,
        execution_time=exec_time,
        test_results=test_results,
    )


@app.get("/health")
async def health_check():
    """Health check endpoint"""
    try:
        if client is None:
            raise RuntimeError("Docker client not available")
        client.ping()
        return {"status": "healthy", "docker": "connected"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Health check failed: {str(e)}")


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
