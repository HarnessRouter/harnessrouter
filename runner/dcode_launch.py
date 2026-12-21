"""dcode's own entry point (deepagents_code:cli_main, its `dcode` script), with its ask_user tool never built.

deepagents-code 0.2.1 builds a session's agent with AskUserMiddleware unless create_cli_agent is given
enable_ask_user=False (deepagents_code/agent.py: the parameter defaults to True, and the middleware is added
under it), and its ACP path passes nothing. So every turn offered the model `ask_user`, and the middleware's
system-prompt section told it "You have access to the `ask_user` tool"; a call failed the turn with the ACP
server's "ACP limitation" (deepagents_acp/server.py). No flag, environment variable or config turns it off.
The ACP path imports create_cli_agent when it builds a session's agent (deepagents_code/main.py,
_run_acp_cli_async: `from deepagents_code.agent import create_cli_agent`), so the name replaced here, before
cli_main runs, is the one it calls.

A question for the person is the platform's ask_user, served as an MCP tool on a setup that asks
(runner/server.py, _OWN_QUESTION_TOOLS); on an autonomous one the agent has no question tool at all.

Run with dcode's own interpreter and -P, so this file's folder is not on its import path. dcode's packages are
imported inside main(): they live in dcode's own environment, never the runner's."""
import sys


def main() -> int:
    import deepagents_code.agent as agent

    build = agent.create_cli_agent

    def without_ask_user(*args, **kwargs):
        kwargs["enable_ask_user"] = False
        return build(*args, **kwargs)

    agent.create_cli_agent = without_ask_user
    from deepagents_code import cli_main
    return cli_main() or 0


if __name__ == "__main__":
    sys.exit(main())
