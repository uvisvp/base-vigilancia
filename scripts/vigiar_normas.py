#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Vigia das normas: confere, nas fontes oficiais, se alguma norma do banco v12 mudou.

Não altera o banco legislativo. Compara o texto e a situação (vigente, alterada,
revogada) publicados hoje com o retrato da conferência anterior, em
fontes/vigia_normas/, e escreve um relatório por norma alterada. Quem decide o
que muda no banco e nos roteiros é a equipe.

Uso:
  python scripts/vigiar_normas.py --saida DIR [--roteiros PASTA_DO_APP]
  python scripts/vigiar_normas.py --conferir     (texto do banco × fonte de hoje)

Saída em DIR: um .json por norma alterada (titulo, corpo) e resumo.json.
O retrato só é gravado com --gravar.
"""
from __future__ import annotations

import argparse, difflib, json, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / "scripts"))
from atualizar_legislacao_adicional import HEAD, extrair_resposta  # noqa: E402

MANIFESTO = BASE / "dados" / "legislacao_v12" / "manifest.json"
RETRATOS = BASE / "fontes" / "vigia_normas"
# O manifesto não traz o endereço destas; elas têm atualização própria agendada.
COM_ROTINA_PROPRIA = {"IN 75-2020", "RDC 429-2020"}
FALHAS_TOLERADAS = 0.3   # acima disso o problema é geral (rede ou site) e a execução falha

# O AnvisaLegis usa ş, ă, ŕ… no lugar de º, ã, à nos títulos e em parte do texto.
TROCAS = str.maketrans({"ă": "ã", "ş": "º", "ţ": "þ", "ŕ": "à", "ę": "ê", "ő": "õ", "ń": "ñ",
                        "Ă": "Ã", "Ş": "ª", "Ŕ": "À", "Ę": "Ê", "Ő": "Õ", "Ů": "Ù", "ů": "ù", "\xa0": " "})
RUIDO = re.compile(r"Carregando(?:\.\.\.)?|Redações Anteriores|Veja Também|Série Histórica|COPIAR LINK|CRIAR TAGS|"
                   r"IMPRIMIR PDF|(?:VER|FECHAR) NOTAS DE ALTERAÇÃO|Ver mais detalhes", re.I)
NOTA = re.compile(r"\((?:Redação dada|Incluíd|Revogad|Alterad|Acrescid|Vide|Acrescentad|Renumerad|Retificad|Suprimid)[^()]*(?:\([^()]*\)[^()]*)*\)", re.I)


def slug(nome: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", nome.lower()).strip("-")


def separa(texto: str) -> tuple[str, str]:
    """(situação, corpo). No AnvisaLegis o cabeçalho traz os atos que alteraram a norma e a situação."""
    t = re.sub(r"\s+", " ", texto.translate(TROCAS)).strip()
    cab, corte = "", t.find("Ver mais detalhes")
    if 0 <= corte < 6000:
        cab, t = t[:corte], t[corte + len("Ver mais detalhes"):]
        fim = cab.upper().rfind("NOTAS DE ALTERAÇÃO")
        cab = cab[fim + len("NOTAS DE ALTERAÇÃO"):] if fim >= 0 else cab
        cab = re.sub(r"^[\s+|\-]+", "", cab).strip()
    return cab, re.sub(r"\s+", " ", RUIDO.sub(" ", t)).strip()


def situacao(cab: str) -> str:
    c = cab.upper()
    if re.search(r"\bREVOGAD[OA]\b", c):   # "Revogador" é o ato que revoga outros
        return "revogada"
    if "VIGENTE COM ALTERA" in c:
        return "vigente com alterações"
    return "vigente" if "VIGENTE" in c else ""


def frases(corpo: str) -> list[str]:
    """Uma linha por artigo, parágrafo, inciso ou frase, para a diferença sair legível."""
    c = re.sub(r"\s+([,;.:)])", r"\1", corpo)
    c = re.sub(r"\s(?=(?:Art\.? ?\d|§ ?\d|Parágrafo único|ANEXO [IVXL]+\b|CAPÍTULO [IVXL]+\b|[IVXL]{1,7} ?[-–—] ))", "\n", c)
    return [x.strip() for x in re.split(r"\n|(?<=[;.]) (?=[A-ZÁÉÍÓÚÂÊÔÃÕ])", c) if x.strip()]


def baixa(nome: str, url: str) -> str:
    erro = None
    for i in range(4):
        try:
            r = requests.get(url, headers=HEAD, timeout=(20, 120), allow_redirects=True)
            r.raise_for_status()
            return extrair_resposta(r)[0]
        except Exception as e:  # noqa: BLE001 - qualquer falha de rede ou leitura conta como tentativa
            erro = e
            if i < 3:
                time.sleep(5 * 3 ** i)
    raise RuntimeError(f"{type(erro).__name__}: {str(erro)[:160]}")


def endereco(prov: dict) -> str:
    u = prov.get("fonte_texto_utilizada") or prov.get("fonte_oficial") or ""
    return u if u.startswith("http") else ""


def retrato(nome: str, url: str) -> dict:
    cab, corpo = separa(baixa(nome, url))
    return {"norma": nome, "url": url, "cabecalho": cab, "situacao": situacao(cab), "frases": frases(corpo)}


def compara(antes: dict, agora: dict) -> dict | None:
    # espaços e pontuação não contam como mudança de texto
    chave = lambda f: re.sub(r"[\W_]+", " ", f).lower().strip()
    a, b = antes["frases"], agora["frases"]
    ka, kb = [chave(x) for x in a], [chave(x) for x in b]
    junto = lambda k: " ".join(x for x in k if x)
    mudou_texto = junto(ka) != junto(kb)
    mudou_cab = chave(antes["cabecalho"]) != chave(agora["cabecalho"])
    if not mudou_texto and not mudou_cab:
        return None
    tira, poe = [], []
    if mudou_texto:
        for op, i, j, x, y in difflib.SequenceMatcher(None, ka, kb, autojunk=False).get_opcodes():
            if op != "equal":
                tira += a[i:j]
                poe += b[x:y]
    return {"cabecalho": mudou_cab, "saiu": tira, "entrou": poe}


def artigos(linhas: list[str], todas: list[str]) -> list[str]:
    """Artigos em que caem as linhas alteradas (o último 'Art.' antes de cada uma)."""
    alvo, atual, out = set(linhas), "", []
    for f in todas:
        m = re.match(r"Art\.? ?(\d+(?:\.\d+)?(?:-[A-Z])?)", f)
        if m:
            atual = m.group(1)
        if f in alvo and atual and atual not in out:
            out.append(atual)
    return out


def corpo_issue(nome: str, url: str, antes: dict, agora: dict, d: dict, usos: list[dict] | None) -> str:
    L = [f"A fonte oficial de **{nome.replace('-', '/')}** mudou desde a última conferência.", "", f"Fonte: {url}", ""]
    if d["cabecalho"]:
        L += ["### Situação e atos que alteram a norma", "", f"- Antes: {antes['cabecalho'][:900] or '—'}", f"- Agora: {agora['cabecalho'][:900] or '—'}", ""]
    if agora["situacao"] == "revogada" and antes["situacao"] != "revogada":
        L += ["**A norma passou a constar como revogada.** Os roteiros que a citam precisam de revisão.", ""]
    arts = list(dict.fromkeys(artigos(d["saiu"], antes["frases"]) + artigos(d["entrou"], agora["frases"])))
    if arts:
        L += ["### Artigos com mudança", "", ", ".join("art. " + a for a in arts), ""]
    for rot, k in (("Saiu", "saiu"), ("Entrou", "entrou")):
        if d[k]:
            L += [f"### {rot}", ""] + [f"> {x[:700]}\n" for x in d[k][:25]]
            if len(d[k]) > 25:
                L += [f"… e mais {len(d[k]) - 25} trecho(s).", ""]
    if usos is not None:
        L += ["### Roteiros que citam a norma", ""]
        if usos:
            for u in usos:
                marcados = [x for x in u["artigos"] if x in {a.replace(".", "") for a in arts}]
                L.append(f"- {u['roteiro']}" + (f" — **cita artigo alterado: {', '.join(marcados)}**" if marcados else ""))
        else:
            L.append("Nenhuma citação localizada nos roteiros publicados.")
        L.append("")
    L += ["---", "Aviso automático. O banco legislativo **não** foi alterado: confira o texto na fonte, atualize o banco e os roteiros e feche esta issue."]
    return "\n".join(L)[:60000]


def usos_nos_roteiros(app: Path | None, nomes: list[str]) -> dict:
    if not app or not nomes:
        return {}
    r = subprocess.run(["node", str(app / "scripts" / "citacoes-da-norma.cjs"), *nomes], capture_output=True, text=True, timeout=300)
    if r.returncode:
        print("Citações dos roteiros não levantadas:", r.stderr[-400:])
        return {}
    return json.loads(r.stdout)


def coleta(normas: dict) -> tuple[dict, dict]:
    ok, erros = {}, {}
    alvos = {n: endereco(v.get("proveniencia") or {}) for n, v in normas.items()}

    def um(par):
        n, u = par
        try:
            return n, retrato(n, u), None
        except Exception as e:  # noqa: BLE001
            return n, None, str(e)
    with ThreadPoolExecutor(5) as ex:
        for n, ret, e in ex.map(um, [(n, u) for n, u in alvos.items() if u]):
            if ret:
                ok[n] = ret
            else:
                erros[n] = e
    return ok, erros


def conferir(normas: dict) -> int:
    """Texto do banco × fonte de hoje, sem as notas de alteração (o banco não as guarda)."""
    ok, erros = coleta(normas)
    limpa = lambda t: re.sub(r"[\W_]+", " ", NOTA.sub(" ", separa(t)[1])).lower().split()
    for n, ret in ok.items():
        p = normas[n]["proveniencia"]
        arq = BASE / str(p.get("texto") or "").replace("\\", "/")
        if not arq.is_file():
            print(n, "| sem texto guardado")
            continue
        a, b = limpa(arq.read_text(encoding="utf-8")), limpa(" ".join(ret["frases"]))
        s = p.get("status_vigencia")
        trechos = []
        if a != b and len(a) < 60000:
            for op, i, j, x, y in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
                if op != "equal":
                    trechos.append(f"[-{' '.join(a[i:j])[:200]}-]{{+{' '.join(b[x:y])[:200]}+}}")
        print(f"{n} | banco: {s} | fonte: {ret['situacao'] or '—'} | trechos diferentes: {len(trechos)}")
        for t in trechos[:6]:
            print("    ", t)
    for n, e in erros.items():
        print(n, "| ERRO", e)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--saida", type=Path)
    ap.add_argument("--roteiros", type=Path)
    ap.add_argument("--gravar", action="store_true")
    ap.add_argument("--conferir", action="store_true")
    a = ap.parse_args()
    normas = json.loads(MANIFESTO.read_text(encoding="utf-8"))["normas"]
    if a.conferir:
        return conferir(normas)
    if not a.saida:
        ap.error("informe --saida")
    a.saida.mkdir(parents=True, exist_ok=True)
    RETRATOS.mkdir(parents=True, exist_ok=True)
    ok, erros = coleta(normas)
    novas, mudancas, quedas = [], {}, {}
    for n, ret in ok.items():
        arq = RETRATOS / (slug(n) + ".json")
        if not arq.exists():
            # primeira vez: compara com o texto guardado no banco
            guardado = BASE / str(normas[n]["proveniencia"].get("texto") or "").replace("\\", "/")
            minimo = 0.5 * len(guardado.read_text(encoding="utf-8")) if guardado.is_file() else 500
            if sum(map(len, ret["frases"])) < minimo:
                quedas[n] = "a página não traz mais o texto da norma"
                continue
            novas.append(n)
            continue
        antes = json.loads(arq.read_text(encoding="utf-8"))
        # Página de erro ou fora do ar respondendo 200 não é mudança de texto.
        if sum(map(len, ret["frases"])) < 0.5 * sum(map(len, antes["frases"])):
            quedas[n] = "a página voltou com menos da metade do texto anterior"
            continue
        if compara(antes, ret):
            time.sleep(3)
            try:                       # segunda leitura, para descartar resposta incompleta
                ret = retrato(n, ret["url"])
            except Exception as e:     # noqa: BLE001
                erros[n] = str(e)
                continue
            d = compara(antes, ret)
            if d:
                ok[n] = ret
                mudancas[n] = (antes, ret, d)
    usos = usos_nos_roteiros(a.roteiros, list(mudancas))
    for n, (antes, ret, d) in mudancas.items():
        (a.saida / (slug(n) + ".json")).write_text(json.dumps({
            "titulo": f"Norma mudou: {n.replace('-', '/')}",
            "corpo": corpo_issue(n, ret["url"], antes, ret, d, usos.get(n)),
        }, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.gravar:
        for n in novas + list(mudancas):
            (RETRATOS / (slug(n) + ".json")).write_text(json.dumps(ok[n], ensure_ascii=False, indent=0), encoding="utf-8")
    sem_url = [n for n, v in normas.items() if not endereco(v.get("proveniencia") or {}) and n not in COM_ROTINA_PROPRIA]
    resumo = {"conferidas": len(ok), "mudaram": sorted(mudancas), "novas_no_retrato": sorted(novas),
              "sem_resposta": erros, "pagina_sem_texto": quedas, "sem_endereco": sem_url}
    (a.saida / "resumo.json").write_text(json.dumps(resumo, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(resumo, ensure_ascii=False, indent=1))
    return 1 if len(erros) > FALHAS_TOLERADAS * max(1, len(ok) + len(erros)) else 0


if __name__ == "__main__":
    sys.exit(main())
