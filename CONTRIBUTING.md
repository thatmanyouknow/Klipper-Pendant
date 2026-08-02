# Contributing

Bug reports and improvements are welcome.

Before opening a pull request:

1. Keep printer-specific paths, PINs, IP addresses, and macros out of commits.
2. Run `python3 -m py_compile src/pendant_app.py`.
3. Run `python3 -m unittest discover -s tests -v`.
4. Run `bash -n install.sh update.sh uninstall.sh`.
5. Describe any safety-related behavior change clearly.

Changes to jogging, homing, emergency stop, cancellation, or arbitrary G-code execution should include tests and retain conservative defaults.
