# Conector Juno Cupons — MVP

Servidor MCP somente-leitura que expõe as ofertas verificadas do Cupons do Dia (cupons.watigo.app) pra assistentes de IA, em português (EN sob demanda). Spec completa em [SPEC.md](SPEC.md); teste local registrado em [TESTE.md](TESTE.md).

## Como rodar

```bash
cd ~/workspace/cupons-do-dia/conector
python3 server.py            # escuta em http://127.0.0.1:8787/mcp
PORT=9000 python3 server.py  # porta customizada
curl http://127.0.0.1:8787/health
```

Sem dependências: Python 3.12, só biblioteca padrão. Dados em `offers.json` (no MVP, snapshot de demonstração — ver SPEC §8). Chamadas geram `telemetry.log` agregado, sem dados pessoais.

## Ferramentas

| Ferramenta | O que faz |
|---|---|
| `buscar_ofertas` | Busca livre (query + filtros loja/categoria) |
| `ofertas_por_loja` | Ofertas ativas de uma loja (aceita aliases: "Sams" → Sam's Club) |
| `ofertas_por_categoria` | supermercado, farmacia, moda, casa, tech, beleza, cinema, brinquedos, clubes |
| `edicao_atual` | Destaques da edição mais recente + funil (site/grupo/VIP) |

Toda resposta inclui divulgação de afiliado, data de conferência da oferta e link da página da oferta no site.

## Plugar num cliente MCP

Cliente que aceita servidor remoto por URL (quando estiver hospedado com HTTPS):

```json
{
  "mcpServers": {
    "juno-cupons": { "url": "https://cupons.watigo.app/mcp" }
  }
}
```

Localmente, aponte a URL pra `http://127.0.0.1:8787/mcp` (clientes que exigem HTTPS precisam do deploy ou de um túnel).

## Próximos passos pra produção

1. **Feed vivo:** gerar o JSON das ofertas ativas a partir das edições publicadas (substituir o snapshot manual), com expiração automática.
2. **Hospedagem:** Coolify + HTTPS em endpoint público estável; health check em `/health`.
3. **Páginas legais:** política de privacidade e termos publicados no site (exigência dos diretórios).
4. **Rate limit** por IP antes de abrir publicamente.
5. **Submissão aos diretórios:** Claude Connectors Directory e diretórios MCP (MCPTop, Glama, mcpservers.org) — etapa separada, depende de 2 e 3 no ar.
6. **Programas de afiliado:** confirmar o endpoint como propriedade registrada (Amazon Associates e demais) mantendo a divulgação idêntica à dos outros canais.
