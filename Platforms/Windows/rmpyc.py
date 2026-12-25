# Remove all the .pyc files under Lib/ in the source tree.


def deltree(root):
    import os
    from os.path import join

    npyc = 0
    for root, dirs, files in os.walk(root):
        for name in files:
            if name.endswith('.pyc'):
                npyc += 1
                os.remove(join(root, name))

    return npyc

import os.path

lib = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Lib")
npyc = deltree(lib)
print(npyc, ".pyc deleted")
