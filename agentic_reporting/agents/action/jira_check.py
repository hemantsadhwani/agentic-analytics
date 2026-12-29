"""Is Jira reachable with the configured secret? Run by hand after switching it on or changing the token.

    JIRA_SECRET_ID=aref-dev-jira python -m agentic_reporting.agents.action.jira_check

It reads the project and changes nothing. It prints one line: that it works, or why not.
"""

from __future__ import annotations

import sys

from agentic_reporting.agents.action.jira_client import JiraClient, account_from_env, is_on
from agentic_reporting.agents.action.tickets_contract import TicketsUnavailable


def check(jira: JiraClient) -> str:
    """The line to show: Jira answered and the project is there. Raises what stopped it."""
    jira.get(f"/rest/api/3/project/{jira.account.project}")
    return f"Jira reachable, project {jira.account.project} found"


def main() -> int:
    """Check, say it in one line, and return the exit code."""
    if not is_on():
        sys.stdout.write("Jira is off: no secret name is configured.\n")
        return 1
    try:
        line, code = check(JiraClient(account_from_env())), 0
    except LookupError:
        line, code = "Jira answers, but this account does not see the project in the secret.", 1
    except (TicketsUnavailable, ValueError) as problem:
        line, code = str(problem), 1
    except Exception as problem:  # noqa: BLE001  AWS refused the secret: its message may name the account
        line, code = f"The Jira secret could not be read ({type(problem).__name__}).", 1
    sys.stdout.write(f"{line}\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
