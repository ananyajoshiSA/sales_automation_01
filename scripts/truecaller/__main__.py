"""Start the Truecaller name suggester dashboard (docs/truecaller.md).

    python -m scripts.truecaller [--own-numbers data/truecaller/own_numbers.txt] [--port 5055] [--no-browser]
"""

from __future__ import annotations

from scripts.truecaller.web import main

if __name__ == "__main__":
    main()
