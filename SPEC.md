# SPEC — Conector Juno Cupons (MCP)

**Versão:** 0.1 (MVP) · **Data:** 02/dez/2026 · **Operador:** 2 Wings Business LLC (Cupons do Dia / Juno Cupons)
**Tipo:** servidor MCP remoto, somente-leitura, Streamable HTTP (JSON-RPC 2.0)

---

## 1. Posicionamento

O Conector Juno Cupons é o **primeiro conector de cupons verificados em português** para assistentes de IA (Claude, ChatGPT, Cursor e qualquer cliente MCP). Enquanto os conectores existentes no ecossistema reaproveitam feeds genéricos de redes de afiliados em inglês (códigos frequentemente inválidos, sem curadoria), o Juno Cupons entrega:

- **Ofertas verificadas na fonte** — preço oficial conferido na loja antes de publicar; nunca preço inventado, estimado ou "a partir de" sem comprovação.
- **Em português**, para brasileiros que moram nos EUA — o público que nenhum conector atual atende. Respostas em EN quando a pergunta vier em EN.
- **Cobertura que os feeds genéricos não têm:** clubes de atacado (Costco, Sam's Club, BJ's), supermercado e farmácia locais (Publix, Walgreens, CVS), varejo físico e online (Walmart, Target, Amazon, Home Depot, Lowe's, Best Buy, eBay) e ofertas locais de Orlando/FL.
- **Curadoria editorial real:** edições seg/qua/sex + atualização leve diária, produzidas pela operação Cupons do Dia (cupons.watigo.app) — não é um dump automático de feed.

**Promessa ao usuário final:** "ofertas e cupons verificados dos EUA, em português, com o link certo pra comprar e a data em que foram conferidos."

## 2. Ferramentas MCP

Todas somente-leitura, idempotentes, sem autenticação no MVP. Resultados limitados (padrão 10, máx. 20 por chamada).

### 2.1 `buscar_ofertas`
Busca livre nas ofertas ativas.
- **Inputs:** `query` (string, obrigatório — termo livre: produto, marca ou necessidade), `loja` (string, opcional), `categoria` (string, opcional), `lang` (`"pt"` | `"en"`, opcional, padrão `pt`), `limit` (int, opcional).
- **Output:** lista de ofertas (modelo §3) + bloco de divulgação (§4).
- **Exemplos de pergunta:**
  - PT: "Tem cupom de air fryer?" / "O que tem de oferta no Walmart hoje?" / "Quero economizar em supermercado essa semana"
  - EN: "Any deals on air fryers?" / "What's on sale at Costco this week?"

### 2.2 `ofertas_por_loja`
Lista as ofertas ativas de uma loja.
- **Inputs:** `loja` (string, obrigatório — nome ou alias: "Sam's", "Sams Club", "Sam's Club" resolvem igual), `lang`, `limit`.
- **Output:** loja resolvida + lista de ofertas + divulgação.
- **Exemplos:** PT: "O que tem no Sam's Club?" · EN: "Show me Target deals"

### 2.3 `ofertas_por_categoria`
Lista as ofertas ativas de uma categoria.
- **Inputs:** `categoria` (string, obrigatório). Categorias válidas: `supermercado`, `farmacia`, `moda`, `casa`, `tech`, `beleza`, `cinema`, `brinquedos`, `clubes`, `academias`, `achados_penny`, `marketplaces`, `pets`, `restaurantes`, `servicos` (as seis últimas entraram com o feed vivo das edições — slugs conferidos em `offers.json` em 11/dez/2026).
- **Output:** categoria + lista de ofertas + divulgação.
- **Exemplos:** PT: "Ofertas de beleza" / "Tem alguma coisa de cinema?" · EN: "Beauty deals"

### 2.4 `edicao_atual`
Retorna o resumo da edição mais recente publicada (destaques do dia).
- **Inputs:** `lang`, `limit`.
- **Output:** data da edição, nº de ofertas, destaques (top ofertas) + link da página completa da edição + divulgação.
- **Exemplos:** PT: "Qual a edição de hoje do Cupons do Dia?" · EN: "Today's top deals"

## 3. Modelo de dados da oferta

| Campo | Tipo | Descrição |
|---|---|---|
| `id` | string | Identificador estável da oferta (slug) |
| `loja` | string | Nome oficial da loja |
| `titulo` | string | Título editorial da oferta (PT) |
| `preco` | number \| null | Preço atual conferido na fonte (null quando a oferta é mecânica sem preço fixo, ex.: BOGO) |
| `preco_referencia` | number \| null | Preço "de" (antes), quando publicado oficialmente pela loja |
| `moeda` | string | `USD` |
| `mecanica` | string | Como a economia acontece: `preco_direto`, `cupom_codigo`, `cupom_pagina`, `bogo`, `cashback`, `membros` (preço de clube), `gift_card` |
| `codigo_cupom` | string \| null | Código, quando a mecânica for `cupom_codigo` |
| `validade` | string (ISO 8601) \| null | Data/hora final publicada pela loja; null = "enquanto durar" sem data oficial |
| `link` | string | **Link rastreado do Marcelo** quando houver programa de afiliado (Amazon Associates tag `reachvaluecar-20`; Walmart via Impact; eBay EPN); senão, link oficial da loja |
| `link_pagina_oferta` | string | Página individual da oferta em cupons.watigo.app |
| `imagem` | string \| null | URL da foto real do produto (nunca imagem gerada pra produto específico) |
| `logo_verificado` | boolean | Se a loja tem logo oficial verificado no registro de marcas do Cupons (regra R1) |
| `categoria` | string | Uma das categorias de §2.3 |
| `cidade` | string \| null | Quando a oferta é local (ex.: Orlando, FL); null = nacional/online |
| `fonte` | string | Onde o preço foi conferido (página oficial da loja / folheto oficial / app da loja) |
| `verificado_em` | string (ISO 8601) | Quando a oferta foi conferida pela operação |

## 4. Regras de resposta (obrigatórias, valem pra qualquer cliente IA)

1. **Divulgação de afiliado em toda resposta com oferta:** "Alguns links são de afiliado: você não paga nada a mais e o Cupons do Dia pode receber uma comissão." (EN: "Some links are affiliate links: you pay nothing extra and Cupons do Dia may earn a commission.")
2. **Selo de verificação:** cada oferta sai com `verificado_em` visível ("conferido em 02/dez/2026"). Oferta vencida (`validade` no passado) **nunca** é retornada como ativa.
3. **Nunca prometer economia não comprovada:** desconto percentual só aparece quando `preco` e `preco_referencia` oficiais existem; senão, descreve-se a mecânica ("leve 2 pague 1") sem inventar %.
4. **Nunca inventar preço, prazo ou código.** Campo ausente = campo omitido, não preenchido por estimativa.
5. **Preço de clube** (`mecanica: membros`) sempre identificado como "preço pra membros" — nunca apresentado como preço público.
6. **Tom:** direto, em PT (ou EN se `lang=en`), sem superlativo não comprovado ("o mais barato do mundo" é proibido; "o menor preço que conferimos hoje" é permitido quando verdade).

## 5. Funil

Resposta do conector → **página da oferta em cupons.watigo.app** (contexto completo, ofertas relacionadas) → **grupo WhatsApp Juno Cupons** (edições seg/qua/sex) → **Cupons VIP** (US$ 7,99/mês ou US$ 59,90/ano; fundador US$ 4,99/US$ 39,90) para alertas e ofertas exclusivas.

- Toda resposta inclui o link da página da oferta (nunca só o link cru da loja).
- `edicao_atual` inclui o convite pro grupo e a menção ao VIP uma vez, sem repetir em toda chamada.
- Nenhuma ferramenta coleta dados do usuário nem pede login no MVP.

## 6. Telemetria

Registrar por chamada (agregado, **sem dados pessoais**, sem IP bruto, sem transcript da conversa):

- `timestamp`, `ferramenta`, `termo_buscado` (query/loja/categoria normalizados), `lang`, `n_resultados`, `cliente_mcp` (nome/versão que o cliente declarar no `initialize`).
- Finalidade: descobrir o que a audiência pede (insumo editorial pras edições e pro Juno Scout), medir adoção por plataforma e priorizar lojas/categorias.
- Retenção sugerida: 90 dias em log agregado; relatório semanal de termos mais buscados sem resultado (lacunas de cobertura).

## 7. Arquitetura do MVP (implementado)

- **Linguagem/runtime:** Python 3.12, **somente biblioteca padrão** (`http.server`) — zero dependências, zero custo, roda em qualquer VPS/Coolify. Escolha deliberada: o servidor é um adaptador fino sobre um JSON; não precisa de framework.
- **Transporte:** Streamable HTTP — `POST /mcp` com JSON-RPC 2.0 (`initialize`, `ping`, `tools/list`, `tools/call`, notificações ignoradas com 202). `GET /health` pra monitoramento.
- **Fonte de dados v1:** `offers.json` local (estrutura §3), populado com **dados de demonstração realistas marcados como snapshot** — ver §8.
- **Sem escrita, sem auth, sem estado de sessão** (stateless; `Mcp-Session-Id` não é exigido).

## 8. Dados de demonstração × produção (honestidade do MVP)

Os registros em `offers.json` são **exemplos estruturais realistas** (lojas, categorias e mecânicas reais da operação), criados pra testar o protocolo e o formato de resposta. **Não são ofertas vigentes conferidas** — `verificado_em` e `fonte` são coerentes com um snapshot de demonstração e a spec registra isso explicitamente. Em produção, `offers.json` é substituído pelo feed vivo das edições (§9) e nenhum registro entra sem passar pela verificação normal da operação.

## 9. O que falta pra produção

1. **Feed vivo:** endpoint interno no site gerando o JSON das ofertas ativas a partir das edições publicadas (seg/qua/sex + atualização diária), com expiração automática por `validade`. Alternativa transitória: exportação automática da planilha/base da edição a cada publicação.
2. **Hospedagem:** deploy no Coolify com HTTPS, endpoint público estável (sugerido: `https://cupons.watigo.app/mcp` ou subdomínio `conector.cupons.watigo.app/mcp`), health check e restart automático.
3. **Páginas legais (exigidas pelos diretórios):** política de privacidade (o que a telemetria §6 coleta — e o que não coleta) e termos de uso, publicadas em cupons.watigo.app.
4. **Registro das propriedades:** incluir o conector/endpoint na lista de propriedades dos programas de afiliado (Amazon Associates já tem cupons.watigo.app registrado; confirmar cobertura do endpoint MCP e manter a divulgação §4.1 idêntica à dos demais canais).
5. **Submissão aos diretórios:** Claude Connectors Directory, diretórios MCP (MCPTop, Glama, mcpservers.org) e avaliação de superfície no ecossistema OpenAI (apps/connectors) — cada um com seu formulário; a submissão em si é etapa separada desta spec e depende dos itens 2–3 no ar.
6. **Rate limit básico** por IP e limite de `limit` por chamada (já limitado no código) antes de abrir publicamente.
7. **Logo e metadados do conector:** ícone oficial do Juno Cupons (logo tratada, fundo definido) nos tamanhos que cada diretório pedir.

## 10. Fora de escopo (v1)

- Qualquer escrita (salvar oferta, alertas personalizados, conta de usuário).
- Geolocalização do usuário (ofertas locais são marcadas por `cidade`, o cliente pergunta).
- Cashback próprio ou checkout — o conector informa e linka; a compra é na loja.
