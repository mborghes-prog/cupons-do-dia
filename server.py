#!/usr/bin/env python3
"""
Conector Juno Cupons — servidor MCP (MVP, somente-leitura)
Streamable HTTP / JSON-RPC 2.0 usando apenas a biblioteca padrao do Python 3.12.

Fonte de dados: offers.json local (snapshot de demonstracao no MVP;
em producao, substituido pelo feed vivo das edicoes de cupons.watigo.app).

Regras de negocio embutidas (ver SPEC.md secao 4):
- toda resposta com oferta carrega divulgacao de afiliado;
- oferta vencida nunca e retornada como ativa;
- desconto % so e calculado com preco e preco_referencia oficiais;
- nenhum preco/prazo/codigo e inventado: campo ausente = omitido.
"""

import json
import os
import threading
import time
import unicodedata
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA_FILE = BASE / "offers.json"
TELEMETRY_FILE = BASE / "telemetry.log"
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8787"))
PROTOCOL_VERSION = "2025-03-26"

# Rate limit simples por IP (SPEC secao 9.6): janela deslizante em memoria.
RATE_LIMIT_MAX = int(os.environ.get("RATE_LIMIT_PER_MIN", "60"))
RATE_LIMIT_WINDOW = 60.0
_rate_lock = threading.Lock()
_rate_hits = {}


def rate_limited(ip):
    """True se o IP ja estourou o limite na janela; registra a tentativa."""
    now = time.monotonic()
    with _rate_lock:
        hits = _rate_hits.setdefault(ip, deque())
        while hits and now - hits[0] > RATE_LIMIT_WINDOW:
            hits.popleft()
        if len(hits) >= RATE_LIMIT_MAX:
            return True
        hits.append(now)
        if len(_rate_hits) > 10000:  # limpeza oportunista de IPs ociosos
            for k in [k for k, v in _rate_hits.items()
                      if not v or now - v[-1] > RATE_LIMIT_WINDOW]:
                del _rate_hits[k]
        return False

STORE_ALIASES = {
    "sams": "Sam's Club", "sams club": "Sam's Club", "sam's club": "Sam's Club",
    "bjs": "BJ's", "bj's": "BJ's", "amc": "AMC Theatres",
}

DISCLOSURE = {
    "pt": "Divulgacao: alguns links sao de afiliado — voce nao paga nada a mais e o Cupons do Dia pode receber uma comissao.",
    "en": "Disclosure: some links are affiliate links — you pay nothing extra and Cupons do Dia may earn a commission.",
}

LABELS = {
    "pt": {"verified": "conferido em", "members": "preco pra membros", "until": "valido ate",
           "code": "codigo", "none": "Nenhuma oferta ativa encontrada.", "edition": "Edicao"},
    "en": {"verified": "checked on", "members": "member price", "until": "valid until",
           "code": "code", "none": "No active offers found.", "edition": "Edition"},
}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFD", (s or "").lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn").strip()


def load_data():
    with open(DATA_FILE, encoding="utf-8") as f:
        return json.load(f)


def is_active(offer, now):
    v = offer.get("validade")
    if not v:
        return True
    try:
        return datetime.fromisoformat(v) >= now
    except ValueError:
        return False


def active_offers(data):
    now = datetime.now(timezone.utc).astimezone()
    return [o for o in data["offers"] if is_active(o, now)]


def resolve_store(name, offers):
    n = norm(name)
    stores = {norm(o["loja"]): o["loja"] for o in offers}
    if n in stores:  # nome exato da loja como publicado tem prioridade
        return stores[n]
    alias = STORE_ALIASES.get(n)
    if alias and norm(alias) in stores:
        return stores[norm(alias)]
    for o in offers:
        if n and n in norm(o["loja"]):
            return o["loja"]
    return alias or name


def format_offer(o, lang):
    L = LABELS[lang]
    lines = [f"- {o['titulo']} — {o['loja']}"]
    if o.get("preco") is not None:
        price = f"US$ {o['preco']:.2f}"
        if o.get("preco_referencia"):
            pct = round((1 - o["preco"] / o["preco_referencia"]) * 100)
            price += f" (de US$ {o['preco_referencia']:.2f}, -{pct}%)"
        lines.append(f"  {price}")
    if o.get("mecanica") == "membros":
        lines.append(f"  ({L['members']})")
    if o.get("mecanica") == "bogo":
        lines.append("  (leve 2 pague 1)" if lang == "pt" else "  (buy one get one free)")
    if o.get("codigo_cupom"):
        lines.append(f"  {L['code']}: {o['codigo_cupom']}")
    if o.get("validade"):
        lines.append(f"  {L['until']}: {o['validade'][:10]}")
    if o.get("cidade"):
        lines.append(f"  {o['cidade']}")
    ver = o.get("verificado_em", "")[:10]
    lines.append(f"  {L['verified']}: {ver}")
    lines.append(f"  {o['link_pagina_oferta']}")
    lines.append(f"  {o['link']}")
    return "\n".join(lines)


def wrap(offers, lang, header=""):
    L = LABELS[lang]
    if not offers:
        return L["none"]
    body = "\n".join(format_offer(o, lang) for o in offers)
    parts = [p for p in [header, body, DISCLOSURE[lang]] if p]
    return "\n\n".join(parts)


def telemetry(tool, term, lang, n, client=""):
    try:
        rec = {"ts": datetime.now(timezone.utc).isoformat(), "tool": tool,
               "term": term, "lang": lang, "n_results": n, "client": client}
        with open(TELEMETRY_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def tool_buscar_ofertas(args, data, client):
    lang = args.get("lang", "pt")
    limit = min(int(args.get("limit", 10)), 20)
    offers = active_offers(data)
    if args.get("loja"):
        store = resolve_store(args["loja"], offers)
        offers = [o for o in offers if o["loja"] == store]
    if args.get("categoria"):
        cat = norm(args["categoria"])
        offers = [o for o in offers if norm(o["categoria"]) == cat]
    q = norm(args.get("query", ""))
    if q:
        tokens = q.split()
        def score(o):
            hay = norm(f"{o['titulo']} {o['loja']} {o['categoria']}")
            return sum(1 for t in tokens if t in hay)
        offers = [o for o in offers if score(o) > 0]
        offers.sort(key=score, reverse=True)
    offers = offers[:limit]
    telemetry("buscar_ofertas", args.get("query", ""), lang, len(offers), client)
    return wrap(offers, lang)


def tool_ofertas_por_loja(args, data, client):
    lang = args.get("lang", "pt")
    limit = min(int(args.get("limit", 10)), 20)
    offers = active_offers(data)
    store = resolve_store(args.get("loja", ""), offers)
    res = [o for o in offers if o["loja"] == store][:limit]
    telemetry("ofertas_por_loja", store, lang, len(res), client)
    return wrap(res, lang, header=f"{store}:")


def tool_ofertas_por_categoria(args, data, client):
    lang = args.get("lang", "pt")
    limit = min(int(args.get("limit", 10)), 20)
    cat = norm(args.get("categoria", ""))
    res = [o for o in active_offers(data) if norm(o["categoria"]) == cat][:limit]
    telemetry("ofertas_por_categoria", args.get("categoria", ""), lang, len(res), client)
    return wrap(res, lang, header=f"{args.get('categoria', '')}:")


def tool_edicao_atual(args, data, client):
    lang = args.get("lang", "pt")
    limit = min(int(args.get("limit", 5)), 20)
    offers = active_offers(data)[:limit]
    ed = data.get("meta", {}).get("edicao", {})
    L = LABELS[lang]
    header = f"{L['edition']}: {ed.get('titulo', '')} ({ed.get('data', '')}) — {len(active_offers(data))} ofertas ativas"
    footer = ("Pagina completa: https://cupons.watigo.app — Grupo no WhatsApp: Juno Cupons — "
              "Cupons VIP: alertas e ofertas exclusivas por US$ 7,99/mes." if lang == "pt" else
              "Full edition: https://cupons.watigo.app — WhatsApp group: Juno Cupons — "
              "Cupons VIP: alerts and exclusive deals for US$ 7.99/mo.")
    telemetry("edicao_atual", "", lang, len(offers), client)
    return wrap(offers, lang, header=header) + "\n\n" + footer


TOOLS = [
    {"name": "buscar_ofertas",
     "title": "Buscar ofertas verificadas",
     "description": "Busca ofertas e cupons verificados dos EUA (em portugues) por texto livre, com filtros opcionais de loja e categoria. Retorna preco conferido, validade, link da oferta e divulgacao de afiliado.",
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "Termo livre: produto, marca ou necessidade"},
         "loja": {"type": "string"}, "categoria": {"type": "string"},
         "lang": {"type": "string", "enum": ["pt", "en"], "default": "pt"},
         "limit": {"type": "integer", "default": 10}}, "required": ["query"]}},
    {"name": "ofertas_por_loja",
     "title": "Ofertas por loja",
     "description": "Lista as ofertas verificadas ativas de uma loja (Walmart, Amazon, Costco, Sam's Club, Target, Publix etc.).",
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
     "inputSchema": {"type": "object", "properties": {
         "loja": {"type": "string"}, "lang": {"type": "string", "enum": ["pt", "en"], "default": "pt"},
         "limit": {"type": "integer", "default": 10}}, "required": ["loja"]}},
    {"name": "ofertas_por_categoria",
     "title": "Ofertas por categoria",
     "description": "Lista as ofertas verificadas ativas de uma categoria: academias, achados_penny, beleza, casa, cinema, clubes, farmacia, marketplaces, moda, pets, restaurantes, servicos, supermercado, tech.",
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
     "inputSchema": {"type": "object", "properties": {
         "categoria": {"type": "string"}, "lang": {"type": "string", "enum": ["pt", "en"], "default": "pt"},
         "limit": {"type": "integer", "default": 10}}, "required": ["categoria"]}},
    {"name": "edicao_atual",
     "title": "Edição atual do Cupons do Dia",
     "description": "Resumo da edicao mais recente do Cupons do Dia: destaques verificados do dia e link da pagina completa.",
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True},
     "inputSchema": {"type": "object", "properties": {
         "lang": {"type": "string", "enum": ["pt", "en"], "default": "pt"},
         "limit": {"type": "integer", "default": 5}}}},
]

HANDLERS = {
    "buscar_ofertas": tool_buscar_ofertas,
    "ofertas_por_loja": tool_ofertas_por_loja,
    "ofertas_por_categoria": tool_ofertas_por_categoria,
    "edicao_atual": tool_edicao_atual,
}


class Handler(BaseHTTPRequestHandler):
    client_info = ""

    def log_message(self, *a):
        pass

    def _send(self, code, obj=None):
        body = b"" if obj is None else json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _client_ip(self):
        # Atras do proxy do Coolify, o IP real vem no X-Forwarded-For.
        xff = self.headers.get("X-Forwarded-For")
        if xff:
            return xff.split(",")[0].strip()
        return self.client_address[0]

    def _send_429(self):
        body = json.dumps({"jsonrpc": "2.0", "id": None, "error": {
            "code": -32000,
            "message": f"Rate limit exceeded: max {RATE_LIMIT_MAX} requests/minute"}}).encode("utf-8")
        self.send_response(429)
        self.send_header("Content-Type", "application/json")
        self.send_header("Retry-After", "60")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if rate_limited(self._client_ip()):
            self._send_429()
            return
        if self.path == "/health":
            self._send(200, {"status": "ok", "server": "juno-cupons-conector", "version": "0.1.0"})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if rate_limited(self._client_ip()):
            self._send_429()
            return
        if self.path != "/mcp":
            self._send(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            msg = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            self._send(400, {"jsonrpc": "2.0", "id": None,
                             "error": {"code": -32700, "message": "Parse error"}})
            return
        method = msg.get("method", "")
        mid = msg.get("id")
        params = msg.get("params") or {}

        if mid is None:  # notificacao
            self._send(202)
            return

        if method == "initialize":
            ci = params.get("clientInfo") or {}
            Handler.client_info = f"{ci.get('name', '')}/{ci.get('version', '')}"
            self._send(200, {"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "juno-cupons-conector", "version": "0.1.0"}}})
        elif method == "ping":
            self._send(200, {"jsonrpc": "2.0", "id": mid, "result": {}})
        elif method == "tools/list":
            self._send(200, {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            name = params.get("name", "")
            args = params.get("arguments") or {}
            fn = HANDLERS.get(name)
            if not fn:
                self._send(200, {"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text", "text": f"Ferramenta desconhecida: {name}"}],
                    "isError": True}})
                return
            try:
                text = fn(args, load_data(), Handler.client_info)
                self._send(200, {"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text", "text": text}]}})
            except Exception as e:  # nunca derrubar o servidor por uma chamada
                self._send(200, {"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text", "text": f"Erro interno: {e}"}], "isError": True}})
        else:
            self._send(200, {"jsonrpc": "2.0", "id": mid,
                             "error": {"code": -32601, "message": f"Method not found: {method}"}})


if __name__ == "__main__":
    print(f"Juno Cupons Conector ouvindo em http://{HOST}:{PORT}/mcp")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
