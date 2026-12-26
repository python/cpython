@echo off
rem Deprecated entry point for the old location of this script, to be removed in Python 3.21.
echo.WARNING: PCbuild\get_externals.bat is deprecated and slated for removal in Python 3.21; use Platforms\Windows\get_externals.bat instead. 1>&2
call "%~dp0..\Platforms\Windows\get_externals.bat" %*
