import sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import requests
import rede


def resp(status):
    r = requests.Response()
    r.status_code = status
    return r


class Rede(unittest.TestCase):
    def roda(self, efeitos):
        esperas = []
        with mock.patch("rede.requests.get", side_effect=efeitos) as g:
            try:
                return rede.baixar("https://x", dormir=esperas.append), g.call_count, esperas
            except Exception as e:
                return e, g.call_count, esperas

    def test_volta_depois_de_cair(self):
        r, n, esperas = self.roda([requests.ConnectTimeout(), resp(503), resp(200)])
        self.assertEqual((r.status_code, n, esperas), (200, 3, [30, 120]))

    def test_404_nao_repete(self):
        r, n, _ = self.roda([resp(404)])
        self.assertIsInstance(r, requests.HTTPError)
        self.assertEqual(n, 1)

    def test_desiste(self):
        r, n, _ = self.roda([requests.ConnectTimeout()] * 5)
        self.assertIsInstance(r, RuntimeError)
        self.assertEqual(n, 5)


if __name__ == "__main__":
    unittest.main()
