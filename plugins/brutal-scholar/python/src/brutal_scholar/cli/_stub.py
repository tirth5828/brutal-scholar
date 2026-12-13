"""Helpers for subcommands. `pending` marks an action whose workstream has not merged yet."""
from ..errors import NotImplementedYet


def actions(parser):
    """A required `action` subparser group, so `<command> <action>` is parsed like `entry show`."""
    return parser.add_subparsers(dest="action", required=True, parser_class=type(parser))


def pending(command: str, action: str | None = None):
    name = f"{command} {action}" if action else command
    raise NotImplementedYet(f"`brutal-scholar {name}` is not built yet.",
                            "Update the plugin and run /brutal-scholar:setup again.")
