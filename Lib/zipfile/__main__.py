from . import main

if __name__ == "__main__":
    import runpy
    # Prevent shadowing stdlib modules from extracted files
    runpy._remove_sys_path0()
    main()
