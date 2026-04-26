# Compile Patterns

Use this reference when the plan contains delegated work, review gates, retries, or shared state that benefits from a consistent structure.

## Minimal Single-File Skeleton

```python
from __future__ import annotations

from pathlib import Path
import sys

SCRIPT_PATH = Path(__file__).resolve()
PLAN_NAME = SCRIPT_PATH.name.removesuffix(".agentify.py")
PLAN_PATH = SCRIPT_PATH.with_name(f"{PLAN_NAME}.md")
SRC_PATH = SCRIPT_PATH.parent / "src"

if SRC_PATH.is_dir():
    sys.path.insert(0, str(SRC_PATH))

from agentify import ReviewStatus, call_executor, call_reviewer


def main() -> None:
    run_workflow()


if __name__ == "__main__":
    main()
```

The generated file must be zero-config at runtime. Do not require `argparse`, environment variables, or interactive input for the common case.

If the repository uses a `src/` layout and the generated script imports local packages, bootstrap that import path inside the generated file so `python file.agentify.py` works without requiring an editable install first.

Keep the final output to one file. Add small helper functions freely, but do not split the workflow into local modules.

## Agent Step Pattern

Use a helper like this when the plan requires execution plus review:

```python
from agentify import ReviewStatus, call_executor, call_reviewer


def run_agent_step(
    execute_task: str,
    *,
    review_task: str | None = None,
    max_attempts: int = 3,
) -> str:
    current_task = execute_task
    last_output = ""

    for attempt in range(1, max_attempts + 1):
        last_output = call_executor(current_task)

        if review_task is None:
            return last_output

        status, reason = call_reviewer(review_task, last_output)

        if status == ReviewStatus.COMPLETE:
            return last_output

        if status == ReviewStatus.INCOMPLETE:
            if attempt == max_attempts:
                raise RuntimeError(
                    f"Agent task stayed incomplete after {max_attempts} attempts: {reason}"
                )
            current_task = (
                f"{execute_task}\n\n"
                f"Revise the work to satisfy this reviewer feedback:\n{reason}"
            )
            continue

        if status == ReviewStatus.FAILED:
            raise RuntimeError(f"Agent task failed: {reason}")

        raise RuntimeError(f"Agent task cannot continue: {status.value}: {reason}")

    raise RuntimeError("Agent step exhausted attempts without returning")
```

Adjust retry behavior only when the plan defines a different limit or retry policy.

## Translation Heuristics

- Use ordinary functions for deterministic local work such as parsing, transforming, validating, and writing files.
- Use small data structures only when the plan passes shared state across many steps.
- Turn plan checkpoints into assertions, explicit conditional branches, or reviewer gates.
- Keep prompts sent to the executor concrete. Include paths, constraints, acceptance criteria, and prior outputs when the next attempt depends on them.
- Surface waiting or suspended states clearly instead of swallowing them.
- When the plan leaves runtime details unspecified, prefer compile-time constants over runtime parameters.

## Output Defaults

- Default the output file to the plan's sibling path named `<plan_stem>.agentify.py` unless the user requested a different destination.
- Include only imports that the generated file actually uses.
- Prefer `Path` objects for file paths in the generated workflow.
- End with a direct entrypoint so the file runs with `python generated_workflow.agentify.py`.
