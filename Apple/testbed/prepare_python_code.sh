#!/bin/sh
set -e
source "$PROJECT_DIR/Python.xcframework/build/utils.sh"
install_python "Python.xcframework" app
install_site_packages "Python.xcframework" app_packages
