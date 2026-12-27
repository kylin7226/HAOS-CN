import runpy

import zlib_fast

zlib_fast.enable()

from runtime import install

install()
runpy.run_module("supervisor", run_name="__main__")
