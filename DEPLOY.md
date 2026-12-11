# DEPLOY — Conector Juno Cupons (MCP) no Coolify

Guia de publicação do servidor MCP (`server.py`) como aplicação nova no
Coolify self-hosted (coolify.watigo.app), com subdomínio próprio. **Nada aqui
foi executado ainda** — é o roteiro de deploy.

## Endpoint alvo

- **MCP:** `https://mcp.cupons.watigo.app/mcp` (POST, JSON-RPC 2.0)
- **Health check:** `https://mcp.cupons.watigo.app/health` (GET → `{"status": "ok", ...}`)

## 1. DNS (Cloudflare, zona `watigo.app`)

| Tipo | Nome | Destino | Proxy |
|---|---|---|---|
| CNAME | `mcp.cupons` | host do servidor Coolify (o mesmo destino dos demais subdomínios `*.watigo.app` servidos por ele) | DNS only (cinza) até o certificado emitir; depois pode ligar o proxy |

> Se os demais apps do Coolify usam registro A pro IP do servidor, use
> `A  mcp.cupons  <IP do servidor>` no lugar do CNAME — o importante é
> `mcp.cupons.watigo.app` resolver pro host onde o Coolify roda.

## 2. Aplicação no Coolify

1. **New Resource → Application** no projeto desejado.
2. Fonte: repositório `mborghes-prog/cupons-do-dia`, diretório base
   `/conector` (é onde estão `Dockerfile`, `server.py` e `offers.json`).
3. **Build Pack:** Dockerfile (o Coolify detecta o `Dockerfile` do diretório).
4. **Porta exposta:** `8787`.
5. **Domínio:** `https://mcp.cupons.watigo.app` (Coolify emite o certificado
   Let's Encrypt automaticamente após o DNS propagar).
6. **Health check:** habilitar, path `/health`, porta `8787`
   (o `Dockerfile` também declara `HEALTHCHECK` interno).
7. Variáveis de ambiente (já têm defaults no Dockerfile; declarar só pra ajustar):
   - `HOST=0.0.0.0` (obrigatório em container)
   - `PORT=8787`
   - `RATE_LIMIT_PER_MIN=60` (limite por IP; o servidor responde HTTP 429 ao estourar)
8. **Deploy.** Conferir no log: `Juno Cupons Conector ouvindo em http://0.0.0.0:8787/mcp`.

## 3. Verificação pós-deploy

```bash
curl -s https://mcp.cupons.watigo.app/health
# {"status": "ok", "server": "juno-cupons-conector", "version": "0.1.0"}

curl -s -X POST https://mcp.cupons.watigo.app/mcp \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"deploy-check","version":"1.0"}}}'

curl -s -X POST https://mcp.cupons.watigo.app/mcp \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
```

## 4. Atualização do feed de ofertas

O `offers.json` vai embutido na imagem. Pra refletir a edição nova
(seg/qua/sex + atualização diária):

1. Rodar `python3 sync_feed.py` (baixa a edição viva de cupons.watigo.app e
   regenera o `offers.json`, sem ofertas vencidas nem demo).
2. Commit/push do `offers.json` novo e **Redeploy** no Coolify.

Alternativa futura (sem rebuild): montar `offers.json` como volume/arquivo
externo e rodar o `sync_feed.py` por cron no host — o servidor relê o arquivo
a cada chamada, então basta substituir o arquivo, sem restart.

## 5. Observações

- `telemetry.log` é gravado dentro do container (camada efêmera): some em
  rebuilds. Se a telemetria (SPEC §6) precisar persistir, montar um volume
  em `/app` pro arquivo ou direcionar pra log externo numa próxima versão.
- O servidor é stateless e somente-leitura: sem banco, sem segredo, sem
  variável obrigatória além das três acima.
- Rate limit é em memória, por instância — suficiente pro MVP de instância
  única; se escalar pra múltiplas réplicas, mover pra um limitador externo.
