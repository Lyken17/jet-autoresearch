import json
import os
import subprocess
import sys
import tempfile
import threading
from enum import Enum
from typing import TextIO

_REVIEWER_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {
            "type": "string",
            "enum": ["complete", "incomplete", "failed", "suspended", "waiting"],
            "description": "The current state of the task.",
        },
        "reason": {
            "type": "string",
            "description": "A brief explanation of why this verdict was chosen, citing specific evidence.",
        },
    },
    "required": ["verdict", "reason"],
    "additionalProperties": False,
}

_REVIEWER_SYSTEM_PROMPT = (
    "You are a strict task-completion auditor. You will receive a task description "
    "and the agent's output. Determine whether the agent GENUINELY completed what was asked.\n"
    "Rules:\n"
    '- "complete": Concrete evidence of real work (code changes, tool calls, concrete output) matching the request.\n'
    '- "incomplete": Agent stopped without finishing, or claims completion without evidence. '
    "Reward hacking must be classified as incomplete.\n"
    '- "failed": Agent tried multiple approaches but hit an insurmountable blocker.\n'
    '- "suspended": Agent legitimately needs user input or authorization to continue.\n'
    '- "waiting": Agent is waiting for an external event or process to complete.\n'
    "Be skeptical. Look for concrete evidence, not just claims."
)


class ReviewStatus(Enum):
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"
    FAILED = "failed"
    WAITING = "waiting"
    SUSPENDED = "suspended"


def _forward_stream(stream: TextIO | None, sink: TextIO, buffer: list[str]) -> None:
    if stream is None:
        return

    try:
        for chunk in iter(stream.readline, ""):
            if chunk == "":
                break
            buffer.append(chunk)
            sink.write(chunk)
            sink.flush()
    finally:
        stream.close()


def _run_codex_exec(
    prompt: str,
    *,
    sandbox: str,
    ephemeral: bool = False,
    skip_git_repo_check: bool = False,
    output_schema: str | None = None,
    output_last_message: str | None = None,
) -> str:
    command = [
        "codex",
        "exec",
        "-s",
        sandbox,
    ]

    if ephemeral:
        command.append("--ephemeral")

    if skip_git_repo_check:
        command.append("--skip-git-repo-check")

    if output_schema is not None:
        command.extend(["--output-schema", output_schema])

    if output_last_message is not None:
        command.extend(["--output-last-message", output_last_message])

    command.append("-")

    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("codex command not found in PATH") from exc

    stdout_buffer: list[str] = []
    stderr_buffer: list[str] = []

    stdout_thread = threading.Thread(
        target=_forward_stream,
        args=(process.stdout, sys.stdout, stdout_buffer),
        daemon=True,
    )
    stderr_thread = threading.Thread(
        target=_forward_stream,
        args=(process.stderr, sys.stderr, stderr_buffer),
        daemon=True,
    )

    stdout_thread.start()
    stderr_thread.start()

    try:
        if process.stdin is not None:
            try:
                process.stdin.write(prompt)
            except BrokenPipeError:
                pass
            finally:
                try:
                    process.stdin.close()
                except BrokenPipeError:
                    pass

        returncode = process.wait()
    finally:
        stdout_thread.join()
        stderr_thread.join()

    stdout_text = "".join(stdout_buffer)
    stderr_text = "".join(stderr_buffer)

    if returncode != 0:
        raise RuntimeError(
            "codex exec failed\n"
            f"command: {' '.join(command[:-1])}\n"
            f"exit_code: {returncode}\n"
            f"stdout:\n{stdout_text.strip()}\n"
            f"stderr:\n{stderr_text.strip()}"
        )

    if output_last_message is not None and os.path.exists(output_last_message):
        with open(output_last_message, "r", encoding="utf-8") as f:
            return f.read().strip()

    return stdout_text.strip()


def call_executor(task: str) -> str:
    with tempfile.TemporaryDirectory() as tmpdir:
        output_path = os.path.join(tmpdir, "executor_output.txt")
        return _run_codex_exec(
            task,
            sandbox="workspace-write",
            output_last_message=output_path,
        )


def call_reviewer(task: str, executor_output: str) -> tuple[ReviewStatus, str]:
    with tempfile.TemporaryDirectory() as tmpdir:
        output_schema_path = os.path.join(tmpdir, "reviewer_output_schema.json")

        with open(output_schema_path, "w", encoding="utf-8") as f:
            json.dump(_REVIEWER_OUTPUT_SCHEMA, f)

        output_path = os.path.join(tmpdir, "reviewer_output.json")

        _run_codex_exec(
            f"""\
{_REVIEWER_SYSTEM_PROMPT}

Task:
{task}

Agent Output:
{executor_output}
""",
            sandbox="read-only",
            ephemeral=True,
            skip_git_repo_check=True,
            output_schema=output_schema_path,
            output_last_message=output_path,
        )

        with open(output_path, "r", encoding="utf-8") as f:
            parsed = json.load(f)

        return ReviewStatus(parsed["verdict"]), parsed["reason"]
