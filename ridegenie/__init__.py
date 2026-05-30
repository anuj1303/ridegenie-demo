"""
ridegenie — one-line installer for the India RideGenie Databricks demo.

Usage (inside a Databricks notebook):

    %pip install git+https://github.com/anuj1303/ridegenie-demo.git
    dbutils.library.restartPython()

    import ridegenie
    ridegenie.help()
    ridegenie.list_demos()
    ridegenie.install('india-ridegenie')        # data + Genie + dashboard + app

Locally (with a Databricks CLI profile):

    ridegenie.install('india-ridegenie', profile='FreeEdition')
"""
import json
from importlib import resources

from .installer import install, Installer  # noqa: F401

__version__ = "0.1.0"
__all__ = ["install", "list_demos", "help", "Installer", "__version__"]


def list_demos():
    """Print the demos bundled in this package."""
    conf_dir = resources.files("ridegenie").joinpath("conf")
    print("\n📦  Available RideGenie demos:\n")
    for entry in conf_dir.iterdir():
        if entry.name.endswith(".json"):
            c = json.loads(entry.read_text(encoding="utf-8"))
            print(f"   • {c['name']:<18} {c['title']}")
            print(f"     {c['description'][:110]}…\n")
    print("Install with:  ridegenie.install('india-ridegenie')\n")


def help():
    """Print quick-start help."""
    print(__doc__)
    print("Options for install():")
    print("  demo           demo name (default 'india-ridegenie')")
    print("  catalog        target UC catalog   (default 'workspace')")
    print("  schema         target UC schema    (default 'india_rides_workshop')")
    print("  warehouse_id   SQL warehouse to use (default: first running/available)")
    print("  install_app    also deploy the FastAPI app (default True)")
    print("  profile        Databricks CLI profile (only needed when running locally)")
    print("  overwrite      reinstall over existing assets (default False)\n")
