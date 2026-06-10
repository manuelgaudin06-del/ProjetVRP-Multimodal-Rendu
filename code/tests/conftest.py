"""Place le dossier `code/` sur sys.path pour que `import src...` fonctionne
quand pytest est lancé depuis `code/` (les tests n'ont pas besoin du serveur)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def pytest_configure(config):
    # PuLP 3.x émet des DeprecationWarning annonçant son API 4.0 (on borne pulp<4) :
    # bruit non pertinent pour nos tests.
    config.addinivalue_line("filterwarnings", "ignore::DeprecationWarning:pulp")
