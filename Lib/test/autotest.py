# This should be equivalent to running regrtest.py from the cmdline.
# It can be especially handy if you're in an interactive shell, e.g.,
# from test import autotest.
from test.libregrtest.main import main

# Don't run the tests again in multiprocessing children which import
# the main module as __mp_main__ when it is run with "python -m".
if __name__ != '__mp_main__':
    main()
