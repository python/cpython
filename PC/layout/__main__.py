if __name__ == "__main__":
    import pathlib
    import runpy
    import sys

    print(
        "WARNING: This script is deprecated and slated for removal in Python 3.21; "
        "execute the `Platforms/Windows/layout` directory instead "
        "(i.e. `python Platforms/Windows/layout`)\n",
        file=sys.stderr,
    )

    checkout = pathlib.Path(__file__).parent.parent.parent

    runpy.run_path(
        checkout / "Platforms" / "Windows" / "layout", run_name="__main__"
    )
