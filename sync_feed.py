#!/usr/bin/env python3
"""
sync_feed.py — Feed vivo do Conector Juno Cupons.

Baixa a edicao publicada em https://cupons.watigo.app (a pagina embute as
ofertas num array JS `const offers = [...]` e o registro de marcas em
`const brands = [...]` no proprio index.html), converte cada oferta pro
modelo de dados da SPEC secao 3 e grava offers.json.

Regras (SPEC secao 4 — nunca inventar):
- oferta vencida NUNCA entra (expiresAt <= agora, ou validDate anterior a
  hoje em America/New_York — mesma semantica da funcao expiry() da pagina);
- registros demo/rascunho da pagina sao excluidos;
- oferta com startsDate futura (ainda nao comecou) e excluida;
- preco so e extraido quando publicado explicitamente no titulo da oferta
  ("por US$ X", opcionalmente "de US$ Y") ou nos textos dos links da oferta;
  fora isso, preco/preco_referencia ficam null;
- imagem so entra se for URL http(s); a pagina embute fotos como data URI
  base64, que NAO sao URLs — nesses casos o campo fica null;
- categoria e mapeada pras categorias da SPEC secao 2.3 quando ha
  equivalente; categorias da pagina sem equivalente (pets, restaurantes,
  servicos, academias, achados penny, marketplaces) sao mantidas em slug
  proprio e sinalizadas no meta.avisos — nunca forcadas numa categoria
  errada.

Uso:
    python3 sync_feed.py                 # baixa a pagina viva e grava offers.json
    python3 sync_feed.py --html arquivo  # usa um HTML salvo (teste/offline)
    python3 sync_feed.py --dry-run       # so imprime o resumo, nao grava

Somente biblioteca padrao do Python 3.12.
"""

import argparse
import json
import re
import sys
import time
import unicodedata
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
OUT_FILE = BASE / "offers.json"
PAGE_URL = "https://cupons.watigo.app/"
USER_AGENT = "JunoCuponsConectorSync/1.0 (+https://cupons.watigo.app)"

CLUB_STORES = {"Costco", "Sam's Club", "BJ's"}

# Categorias da pagina -> categorias da SPEC secao 2.3 (equivalentes diretos).
CATEGORY_MAP = {
    "Beleza": "beleza",
    "Perfumes": "beleza",
    "Farmácia e cuidados pessoais": "farmacia",
    "Supermercado": "supermercado",
    "Moda e acessórios": "moda",
    "Joias e relógios": "moda",
    "Cinema": "cinema",
    "Atrações e lazer": "cinema",
    "Móveis": "casa",
    "Brinquedos": "brinquedos",
}

FONTE_MAP = {
    "oficial": "página oficial da loja",
    "parceiro": "página oficial do parceiro",
    "comunidade": "relato da comunidade (conferido pela operação)",
    "agregador": "agregador de cupons (conferido pela operação)",
}

WEEKDAYS_PT = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
               "sexta-feira", "sábado", "domingo"]


# --------------------------------------------------------------------------
# America/New_York sem depender de tzdata: EDT (UTC-4) do 2o domingo de marco
# as 2h locais ao 1o domingo de novembro as 2h locais; EST (UTC-5) no resto.
# --------------------------------------------------------------------------

def _nth_weekday(year, month, weekday, n):
    d = date(year, month, 1)
    delta = (weekday - d.weekday()) % 7
    return d + timedelta(days=delta + 7 * (n - 1))


def et_offset_on(d):
    """Offset de America/New_York vigente no dia d (date)."""
    dst_start = _nth_weekday(d.year, 3, 6, 2)   # 2o domingo de marco
    dst_end = _nth_weekday(d.year, 11, 6, 1)    # 1o domingo de novembro
    return timedelta(hours=-4) if dst_start <= d < dst_end else timedelta(hours=-5)


def et_today(now_utc):
    off = et_offset_on(now_utc.date())
    local = now_utc + off
    # refinamento: recalcula com a data local resultante
    off2 = et_offset_on(local.date())
    if off2 != off:
        local = now_utc + off2
    return local.date()


def et_end_of_day_iso(valid_date):
    """validDate (YYYY-MM-DD) -> instante final do dia em ET, ISO com offset."""
    d = date.fromisoformat(valid_date)
    off = et_offset_on(d)
    sign = "-" if off.total_seconds() < 0 else "+"
    hh = abs(int(off.total_seconds() // 3600))
    return f"{valid_date}T23:59:59{sign}{hh:02d}:00"


def norm(s):
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return s.replace("’", "'").strip()


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "_", norm(s)).strip("_")


# --------------------------------------------------------------------------
# Extracao dos arrays JS embutidos na pagina
# --------------------------------------------------------------------------

def extract_js_array(html, marker):
    """Retorna a lista Python do array JS iniciado por `marker` (ex.: 'const offers =')."""
    i = html.index(marker)
    start = html.index("[", i)
    depth, in_str, esc = 0, False, False
    for j in range(start, len(html)):
        c = html[j]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        else:
            if c == '"':
                in_str = True
            elif c == "[":
                depth += 1
            elif c == "]":
                depth -= 1
                if depth == 0:
                    return json.loads(html[start:j + 1])
    raise ValueError(f"array nao fechado: {marker}")


def extract_const_str(html, name):
    m = re.search(rf"const\s+{name}\s*=\s*'([^']*)'", html)
    return m.group(1) if m else None


def _read_body(resp):
    import http.client
    chunks = []
    while True:
        try:
            chunk = resp.read(65536)
        except http.client.IncompleteRead as e:
            chunks.append(e.partial)
            break
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks)


def _fetch_range(url, start, end):
    """Baixa bytes[start:end] retomando do ponto em que a conexao cair:
    cada tentativa rende um pedaco parcial; o proximo Range continua dele."""
    import http.client
    data = b""
    total = None
    attempts = 0
    while attempts < 60:
        if total is not None and len(data) >= total - start:
            break  # ultimo pedaco vai alem do EOF: encerra no tamanho real
        if start + len(data) > end:
            break
        attempts += 1
        cur = start + len(data)
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT, "Accept-Encoding": "identity",
            "Range": f"bytes={cur}-{end}"})
        try:
            resp = urllib.request.urlopen(req, timeout=60)
        except Exception:
            time.sleep(0.5)  # backoff: o host limita rajadas de requisicoes
            continue
        if resp.status == 200:  # servidor ignorou o Range: corpo inteiro
            body = _read_body(resp)
            if b"</html>" in body:
                return body, len(body)
            continue
        crange = resp.headers.get("Content-Range", "")
        m = re.match(r"bytes (\d+)-(\d+)/(\d+)", crange)
        if not m or int(m.group(1)) != cur:
            continue
        total = int(m.group(3))
        try:
            while True:
                want = end - (start + len(data)) + 1
                if want <= 0:
                    break
                chunk = resp.read(min(65536, want))
                if not chunk:
                    break
                data += chunk
        except http.client.IncompleteRead as e:
            data += e.partial[:max(0, end - (start + len(data)) + 1)]
        except Exception:
            pass
    expected = (min(end, total - 1) if total is not None else end) - start + 1
    if len(data) < expected:
        raise RuntimeError(f"falha ao baixar bytes {start}-{end} de {url}")
    return data, total


def fetch_page(url):
    """Baixa a pagina em pedacos (Range requests) retomaveis: a conexao com
    o host fecha no meio de documentos grandes com frequencia."""
    CHUNK = 262144
    data = b""
    total = None
    pos = 0
    while total is None or pos < total:
        piece, total = _fetch_range(url, pos, pos + CHUNK - 1)
        if piece is not None and pos == 0 and total == len(piece) and b"</html>" in piece:
            return piece.decode("utf-8", "replace")
        data += piece
        pos += len(piece)
    html = data.decode("utf-8", "replace")
    if "const offers" not in html:
        raise RuntimeError(f"pagina baixada sem o array de ofertas: {url}")
    return html


# --------------------------------------------------------------------------
# Conversao
# --------------------------------------------------------------------------

def parse_money(txt):
    """'1.299,00' / '249' / '99,99' (formato BR) -> float."""
    t = txt.strip().replace(".", "").replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


PRICE_RE = re.compile(r"por\s+US\$\s*([\d.]+(?:,\d{1,2})?)")
REF_RE = re.compile(r"de\s+US\$\s*([\d.]+(?:,\d{1,2})?)")


def extract_price(texts):
    """Extrai (preco, preco_referencia) SOMENTE do titulo editorial da oferta
    (campo value da pagina), no formato publicado 'por US$ X' com '(de US$ Y)'
    opcional. Pacotes 'N por US$ X' sao ignorados (preco seria do conjunto,
    nao do item). Precos de itens secundarios nos links NAO sao o preco da
    oferta — por isso os links nao entram aqui. Sem match: (None, None)."""
    for text in texts:
        if not text:
            continue
        for m in PRICE_RE.finditer(text):
            before = text[:m.start()].rstrip()
            if re.search(r"(?:^|[;:]\s*)\d{1,2}$", before):
                continue  # "5 por US$ 28" no inicio da frase = preco do pacote
            preco = parse_money(m.group(1))
            if preco is None:
                continue
            ref = None
            rm = REF_RE.search(text)
            if rm:
                cand = parse_money(rm.group(1))
                if cand is not None and cand > preco:
                    ref = cand
            return preco, ref
    return None, None


def infer_mecanica(offer, value_norm):
    if offer.get("code"):
        return "cupom_codigo"
    desc = norm(f"{offer.get('value', '')} {offer.get('description', '')}")
    if re.search(r"\bbogo\b|compre \d+.{0,20}leve \d+|leve \d+ pague \d+", desc):
        return "bogo"
    store = (offer.get("store") or "").replace("’", "'")
    if store in CLUB_STORES:
        return "membros"
    if "gift card" in desc or "giftcard" in desc:
        return "gift_card"
    if "cashback" in desc:
        return "cashback"
    return "preco_direto"


def infer_categoria(offer):
    cat = offer.get("category") or ""
    store = (offer.get("store") or "").replace("’", "'")
    if store in CLUB_STORES:
        return "clubes", None
    if cat in CATEGORY_MAP:
        return CATEGORY_MAP[cat], None
    if cat == "Casa e eletrônicos":
        return ("tech" if store in {"Best Buy", "Amazon"} else "casa"), None
    slug = slugify(cat)
    return slug, cat  # sem equivalente na SPEC 2.3: mantem slug e sinaliza


def is_expired(offer, now_utc, today_et):
    exp = offer.get("expiresAt")
    if exp:
        try:
            return datetime.fromisoformat(exp) <= now_utc
        except ValueError:
            pass
    vd = offer.get("validDate")
    if vd:
        try:
            return today_et > date.fromisoformat(vd)
        except ValueError:
            pass
    return False


def convert(offer, brand_keys, now_utc, today_et):
    store_raw = (offer.get("store") or "").strip()
    store = store_raw.replace("’", "'")
    value = (offer.get("value") or "").strip()

    preco, preco_ref = extract_price([value])

    categoria, cat_sem_equiv = infer_categoria(offer)

    foto = offer.get("foto") or offer.get("art")
    imagem = foto if isinstance(foto, str) and foto.startswith(("http://", "https://")) else None

    validade = None
    if offer.get("expiresAt"):
        validade = offer["expiresAt"]
    elif offer.get("validDate"):
        validade = et_end_of_day_iso(offer["validDate"])

    logo_ok = False
    for label in store_raw.split("·"):
        if norm(label) in brand_keys:
            logo_ok = True
            break

    fonte_tipo = offer.get("fonteTipo")
    rec = {
        "id": offer["id"],
        "loja": store,
        "titulo": value,
        "preco": preco,
        "preco_referencia": preco_ref,
        "moeda": "USD",
        "mecanica": infer_mecanica(offer, norm(value)),
        "codigo_cupom": offer.get("code") or None,
        "validade": validade,
        "link": offer.get("url") or PAGE_URL,
        "link_pagina_oferta": f"{PAGE_URL}?oferta={offer['id']}",
        "imagem": imagem,
        "logo_verificado": logo_ok,
        "categoria": categoria,
        "cidade": offer.get("city") or None,
        "fonte": FONTE_MAP.get(fonte_tipo, "edição publicada em cupons.watigo.app"),
        "verificado_em": offer.get("verificadoEm"),
    }
    return rec, cat_sem_equiv


def main():
    ap = argparse.ArgumentParser(description="Gera offers.json a partir da edicao viva de cupons.watigo.app")
    ap.add_argument("--html", help="usa um arquivo HTML salvo em vez de baixar a pagina")
    ap.add_argument("--dry-run", action="store_true", help="so imprime o resumo; nao grava offers.json")
    args = ap.parse_args()

    html = Path(args.html).read_text(encoding="utf-8") if args.html else fetch_page(PAGE_URL)
    raw_offers = extract_js_array(html, "const offers =")
    brands = extract_js_array(html, "const brands =")
    edicao_data = extract_const_str(html, "VERSAO_EDICAO")
    atualizado_em = extract_const_str(html, "ATUALIZADO_EM_ISO")

    brand_keys = set()
    for b in brands:
        if b.get("logo"):
            brand_keys.add(norm(b.get("name", "")))
            for a in b.get("aliases") or []:
                brand_keys.add(norm(a))

    now_utc = datetime.now(timezone.utc)
    today_et = et_today(now_utc)

    offers, avisos = [], []
    n_demo = n_vencidas = n_futuras = 0
    cats_fora_spec = set()
    sem_preco = 0
    for o in raw_offers:
        if o.get("demo") or o.get("rascunho"):
            n_demo += 1
            continue
        if is_expired(o, now_utc, today_et):
            n_vencidas += 1
            continue
        sd = o.get("startsDate")
        if sd:
            try:
                if today_et < date.fromisoformat(sd):
                    n_futuras += 1
                    continue
            except ValueError:
                pass
        rec, cat_fora = convert(o, brand_keys, now_utc, today_et)
        if cat_fora:
            cats_fora_spec.add(cat_fora)
        if rec["preco"] is None:
            sem_preco += 1
        offers.append(rec)

    if cats_fora_spec:
        avisos.append(
            "Categorias da pagina sem equivalente na SPEC secao 2.3, mantidas em slug "
            "proprio (dado fiel a edicao; SPEC deve ser emendada): "
            + ", ".join(sorted(cats_fora_spec)))
    if any(o["imagem"] is None for o in offers):
        avisos.append(
            "Campo imagem: a pagina embute fotos como data URI base64 (nao sao URLs); "
            "imagem fica null nas ofertas sem foto em URL http(s).")
    if sem_preco:
        avisos.append(
            f"{sem_preco} oferta(s) sem preco extraivel do titulo publicado "
            "('por US$ X'): preco/preco_referencia = null, conforme SPEC secao 4.4.")

    titulo_edicao = "Edição — Cupons do Dia"
    if edicao_data:
        try:
            wd = WEEKDAYS_PT[date.fromisoformat(edicao_data).weekday()]
            titulo_edicao = f"Edição de {wd} — Cupons do Dia"
        except ValueError:
            pass

    data = {
        "meta": {
            "tipo": "feed_vivo",
            "fonte_url": PAGE_URL,
            "gerado_em": now_utc.isoformat(),
            "edicao": {"data": edicao_data, "titulo": titulo_edicao,
                       "atualizado_em": atualizado_em},
            "total_bruto_pagina": len(raw_offers),
            "excluidas_demo_rascunho": n_demo,
            "excluidas_vencidas": n_vencidas,
            "excluidas_nao_iniciadas": n_futuras,
            "avisos": avisos,
        },
        "offers": offers,
    }

    print(f"Brutas na pagina: {len(raw_offers)} | demo/rascunho: {n_demo} | "
          f"vencidas: {n_vencidas} | nao iniciadas: {n_futuras} | convertidas: {len(offers)}")
    for a in avisos:
        print("AVISO:", a)
    if not args.dry_run:
        OUT_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"Gravado: {OUT_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
