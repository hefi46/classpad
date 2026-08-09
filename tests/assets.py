"""Shared binary test assets.

Kept in one place because the reason this has to be a *real* image is easy to
miss: since the 2026-08-03 corrupt-icon fix, plugin_manager.validate_manifest()
actually decodes the icon with pygame.image.load() rather than just checking
the file exists, so magic-number-only or placeholder bytes are rejected. Both
the client suite (tests/test_plugin_manager.py) and the server suite
(tests/server/test_server_admin.py, whose upload and website-tile-creator
routes reuse that same validation) need a loadable one.

Stdlib-only on purpose — the server suite skips itself when Flask is missing
(see tests/server/conftest.py), and importing this must not disturb that.
"""

import base64

# A real, minimal 1x1 PNG.
MINIMAL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVQImWP4"
    "//8/AAX+Av5Y8msOAAAAAElFTkSuQmCC"
)
