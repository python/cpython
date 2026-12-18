.. section: Core and Builtins

The JIT now avoids unnecessary instruction pointer updates and executor
validity checks when popping references that do not deallocate their objects.
