"""让 python -m astrareport 可以直接运行。"""
from .cli import main

raise SystemExit(main())
