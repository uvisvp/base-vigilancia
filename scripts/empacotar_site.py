"""Monta o site publicado com os JSON de dados/ comprimidos (X.json -> X.json.gz).

O repositório e os geradores continuam com os .json; só a cópia publicada muda.
O app lê os dois formatos desde a versão 20261222-1.
Uso: python scripts/empacotar_site.py SAIDA [--pasta dados/subpasta]
"""
import argparse, gzip, os, shutil
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
FORA = {".git", ".github"}


def copia(par):
    origem, saida = par
    rel = origem.relative_to(RAIZ)
    destino = Path(saida) / rel
    destino.parent.mkdir(parents=True, exist_ok=True)
    if rel.parts[0] == "dados" and rel.suffix == ".json":
        destino = destino.with_name(destino.name + ".gz")
        dados = origem.read_bytes()
        # mtime fixo: o mesmo conteúdo gera sempre o mesmo arquivo
        destino.write_bytes(gzip.compress(dados, 6, mtime=0))
        return len(dados), destino.stat().st_size
    shutil.copyfile(origem, destino)
    n = origem.stat().st_size
    return n, n


def main():
    a = argparse.ArgumentParser()
    a.add_argument("saida")
    a.add_argument("--pasta", default=".")
    o = a.parse_args()
    saida = Path(o.saida).resolve()
    if saida == RAIZ or RAIZ in saida.parents:
        raise SystemExit("A saída precisa ficar fora do repositório.")
    arquivos = [p for p in (RAIZ / o.pasta).rglob("*") if p.is_file() and p.relative_to(RAIZ).parts[0] not in FORA]
    if not arquivos:
        raise SystemExit("Nenhum arquivo para publicar.")
    with ProcessPoolExecutor(max(1, (os.cpu_count() or 2) - 1)) as ex:
        r = list(ex.map(copia, [(p, str(saida)) for p in arquivos], chunksize=64))
    (saida / ".nojekyll").touch()
    antes, depois = (sum(x[i] for x in r) / 1e6 for i in (0, 1))
    print(f"{len(r)} arquivos: {antes:.0f} MB -> {depois:.0f} MB")
    if depois > 950:
        raise SystemExit("O site passaria do limite de 1 GB do GitHub Pages.")


if __name__ == "__main__":
    main()
