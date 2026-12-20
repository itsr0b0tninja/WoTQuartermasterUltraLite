"""PyInstaller entry point retaining the source package imports."""
import sys
from src.main import main

if __name__ == "__main__":
    sys.exit(main())
