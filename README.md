# Klastro · servidor MCP de diagnóstico de travamentos silenciosos

> Quando um creator diz *"tá travado faz uma semana"*, o Klastro reconstrói em segundos a linha do tempo real da conta e entrega ao atendente **a prova do que aconteceu e o destino certo do caso**: explicar uma regra, cobrar uma marca parceira ou abrir **um** dossiê reproduzível para QA. Sem inventar dados e sem expor dados pessoais.

Protótipo funcional de **servidor MCP (Model Context Protocol) somente-leitura** em Python, feito para o Desafio de Inovação YouShop 2027 (vaga de Estágio em Desenvolvimento – Integrações com Agentes de IA).

| | |
|---|---|
| **Para quem** | Atendimento ao Creator e QA da YouShop |
| **O que expõe** | 4 tools somente-leitura + 1 resource de políticas, via `stdio` (HTTP opcional) |
| **Desfechos** | exatamente 1 de 3: `RULE_OR_UX_FRICTION`, `EXTERNAL_BRAND_DEPENDENCY`, `SILENT_REGRESSION_SUSPECT` |
| **Segurança** | PII sempre mascarado, RBAC por papel, auditoria JSON de toda invocação, dupla confirmação antes de acionar QA |
| **Verificação** | 159 testes `pytest` passando; demo com 4/4 cenários corretos e 0 PII em claro |

---

## Em 1 minuto (sem termos técnicos)

**O problema.** Depois de uma atualização do app, algumas falhas não geram nenhum erro: o sistema responde "ok", mas o cadastro do creator fica parado. O creator escreve para o suporte algo vago, como *"me afiliei faz 7 dias e não tive retorno"*. Num caso real de 06/11/2026, isso só foi resolvido depois de virar reclamação pública no Reclame Aqui.

**A solução.** O Klastro é um assistente interno para o Atendimento ao Creator. Ele consulta, só para leitura, quatro fontes de dados da conta, da versão do app, da marca parceira e das regras oficiais, e responde com evidências a pergunta "o que aconteceu com esse creator?". Cada caso termina em um de três destinos:

| O que o Klastro encontra | O que acontece |
|---|---|
| É uma regra ou dúvida de uso (ex.: saldo de R$ 15 abaixo do mínimo de R$ 20) | O atendente recebe uma resposta pronta com o guia oficial; Produto recebe a sugestão de melhoria na tela |
| A conta está certa, mas a marca parceira demora para aprovar | O atendente explica o prazo real da marca; o time Comercial é avisado |
| Há uma falha real do sistema, confirmada por dados | O atendente responde com transparência e o QA recebe **um** dossiê pronto para reproduzir o erro |

**Por que é seguro.** O Klastro não altera nada, não aprova nada e não movimenta dinheiro. CPF, e-mail, chave Pix e dados bancários nunca aparecem em claro, cada consulta fica registrada, e o QA só é acionado quando há dupla confirmação, para não virar ruído.

**Está funcionando?** Sim. É um protótipo real em Python, com 159 testes automatizados passando e uma demonstração dos 4 casos que motivaram o projeto:

![Resumo da demonstração: 4 de 4 cenários corretos e 0 dado pessoal em claro](docs/img/demo-resumo.png)

<details>
<summary>Ver a saída completa do cenário 1 (falha silenciosa que vira dossiê para o QA)</summary>

![Cenário 1 da demonstração](docs/img/demo-cenario-1.png)

</details>

---

## 1. O problema

### O que as fontes primárias mostram

| Fonte | Evidência | O que ela revela |
|---|---|---|
| **Reclame Aqui** (`youshop-tecnologia-servicos-e-pagamentos`) | Reputação Ótima (9,9/10 em 6 e 12 meses, 100% respondidas e resolvidas). No recorte de 06/10 a 09/11/2026, **8 das 12 reclamações mais recentes** vêm de creators/afiliados (7 explícitas + 1 de dados bancários); nos 3 relatos anteriores, 100% eram compradores. | O atendimento é bom quando o caso ganha visibilidade, mas está apagando incêndio em canal público para casos que poderiam ser diagnosticados internamente em minutos. |
| Caso A · 06/11/2026 | Creator se afiliou em 30/10 e ficou **7 dias sem retorno**. Resposta da YouShop: *"houve uma instabilidade durante o processo de criação do seu cadastro"*. | **Bug silencioso de estado**: nada explodiu no log, e o erro só apareceu quando virou reclamação pública. |
| Caso B · 14/10/2026 | Creator novo, clientes pedindo cupom, sem retorno do atendimento. O guia oficial já existia. Casos parecidos: link 2YOU (05/11) e limite de 5 amostras (06/10). | **Venda em risco por dúvida contextual**. |
| Caso C · 07/10/2026 | Creator tentou sacar **R$ 15,00** várias vezes e só no Reclame Aqui soube do mínimo de **R$ 20,00**, da taxa de **R$ 3,67** (saques abaixo de R$ 10.000) e do prazo **D+30 cartão / D+2 Pix e boleto**. | **Atrito de regra e UI**, que se resolve na interface, sem IA. |
| Caso D · 29/10 e 05/11/2026 | Recusa na vitrine de afiliados e demora da marca parceira. | **Fronteira com a marca**: a conta está íntegra e quem decide é a marca. |
| **Google Play** (`org.youshop.mobile.app`) | Versão **0.19.5** de **17/11/2026**: *Tela de abandono de carrinho*, *Novo fluxo de cadastro*, *Novo visual na tela de saque*. | Sistema que muda rápido: QA precisa reproduzir falhas relatadas de forma vaga logo depois de cada release. |
| **Modash**, *The Effort Gap: 2026 Report* (17/03/2026) | 60% dos gestores dizem que manter afiliados ativos é o maior desafio. Programas *muito distantes* têm 10% de afiliados ativos; *muito envolvidos*, 71,5% (7x). | Proximidade com o creator move o resultado, e ela precisa escalar sem crescer a equipe na mesma proporção. |

### O ponto cego

Erro HTTP 500 o Sentry ou o Datadog já pegam. O que escapa do monitoramento tradicional é a **falha silenciosa de estado depois do deploy**: a API responde `200 OK`, nada aparece no log do servidor, e o creator fica preso num estado zumbi por dias. Quando ele reclama, usa linguagem vaga e emocional (*"meu cadastro não anda"*, *"meu pedido sumiu"*), e cada relato parece um caso isolado.

### O que descartamos de propósito

* **Chatbot de FAQ para creators**: usar IA para remendar UX quebrada é má prática. Mostrar o mínimo de R$ 20 na tela de saque é ajuste de interface.
* **Triagem genérica de tickets, chargeback ou BI conversacional**: temas saturados que não atacam o ponto cego.

---

## 2. O que o Klastro faz

```mermaid
sequenceDiagram
    autonumber
    actor A as Atendente
    participant G as Agente interno (cliente MCP)
    participant K as Klastro (servidor MCP, somente leitura)
    A->>G: relato vago do creator
    G->>K: get_creator_account_state
    G->>K: get_app_release_and_events (versão do app da conta)
    G->>K: get_brand_affiliation_sla (uma vez por marca da conta)
    G->>K: search_policies_and_clusters (relato + fluxo)
    G->>K: lê youshop://policies/current
    G->>G: dupla confirmação anti-ruído
    G-->>A: 1 desfecho + resposta pronta + evidências com a fonte
```

```mermaid
flowchart TD
    A["Caso montado só com o retorno das tools"] --> B{"Relato de travamento E<br/>(estado inconsistente OU<br/>cluster de 3+ creators sem explicação)?"}
    B -- sim --> Q["SILENT_REGRESSION_SUSPECT<br/>resposta transparente + dossiê reproduzível para QA"]
    B -- não --> C{"Regra vigente explica<br/>com a conta íntegra?"}
    C -- sim --> U["RULE_OR_UX_FRICTION<br/>resposta com guia oficial + dívida de UX para Produto"]
    C -- não --> D{"Pedido na fila de uma marca<br/>com SLA degradado?"}
    D -- sim --> M["EXTERNAL_BRAND_DEPENDENCY<br/>resposta com o SLA real + sinal para Comercial"]
    D -- não --> O["RULE_OR_UX_FRICTION<br/>orientar e pedir detalhes, sem acionar QA"]
```

| Desfecho | Quando | O que gera | QA |
|---|---|---|---|
| `RULE_OR_UX_FRICTION` | Uma regra vigente explica o sintoma e a conta está íntegra (saldo abaixo do mínimo, dúvida de cupom, link 2YOU, amostras) | Resposta personalizada com o link oficial da Central de Ajuda + dívida de UX para Produto | não |
| `EXTERNAL_BRAND_DEPENDENCY` | Conta íntegra, pedido entregue à marca e marca com SLA degradado | Resposta com o SLA real da marca + sinal para Comercial/Relacionamento | não |
| `SILENT_REGRESSION_SUSPECT` | **Dupla confirmação**: relato de travamento + inconsistência real de estado, ou cluster de 3+ creators distintos na mesma versão sem regra ou marca que explique | Resposta transparente + **1 dossiê técnico reproduzível** (versão, passo travado, estado inconsistente, HTTP observado, passos de reprodução, relatos correlacionados com PII mascarado) | sim |

### Uso consciente de IA e de MCP

| Camada | O que faz | Por quê |
|---|---|---|
| **Sem IA** (determinístico) | Regras financeiras, verificações de consistência, limiar de cluster, decisão de acionar QA | Tem que ser previsível, auditável e testável |
| **Com IA** | Interpretar relatos vagos e correlacionar queixas escritas com palavras diferentes que apontam para o mesmo fluxo e a mesma versão | É onde regra fixa falha |
| **Com MCP** | Camada padronizada, somente-leitura e auditável entre o agente do Suporte/QA e 4 fontes heterogêneas (conta, releases e eventos, SLA de marcas, políticas e relatos) | Não acopla o LLM ao banco de produção |

No protótipo, a etapa "com IA" é feita por um intérprete léxico local (`LexicalSymptomInterpreter`), para a demo rodar **sem chave de API paga**. Em produção, ele dá lugar ao LLM conectado ao servidor MCP. A decisão de acionar QA continua determinística nos dois casos.

---

## 3. Arquitetura

```mermaid
flowchart LR
    subgraph Clientes["Clientes MCP"]
        CD["Claude Desktop / agente interno"]
        INS["MCP Inspector"]
        DEMO["demo/run_demo.py"]
    end
    subgraph MCP["mcp_server · server.py"]
        T1["get_creator_account_state"]
        T2["get_app_release_and_events"]
        T3["get_brand_affiliation_sla"]
        T4["search_policies_and_clusters"]
        R1[("youshop://policies/current")]
    end
    subgraph SVC["services"]
        QS["KlastroQueryService<br/>fachada somente-leitura"]
        CA["CaseAssembler"]
        DS["DiagnosisService<br/>QaGate anti-ruído"]
    end
    subgraph SEC["security"]
        RB["rbac.py"]
        MK["masking.py"]
        AU["audit.py → logs/audit.jsonl"]
    end
    REPO["repositories<br/>Protocol + InMemory"]
    SEED[("data/seed_data.py")]
    DOM["domain<br/>contratos Pydantic estritos"]

    CD -- stdio --> MCP
    INS -- stdio --> MCP
    DEMO -- stdio --> MCP
    T1 & T2 & T3 & T4 & R1 --> QS
    QS --> RB & MK & AU
    QS --> REPO --> SEED
    DEMO --> CA --> DS
    QS -.-> DOM
    DS -.-> DOM
```

| Camada | Responsabilidade |
|---|---|
| `domain` | Contratos Pydantic v2 estritos (`strict`, `frozen`, `extra="forbid"`), enums, erros, relógio e nomes das tools. Todo contrato público herda de `PiiSafeModel`, que **recusa ser criado** se encontrar PII em claro. |
| `security` | `masking.py` (CPF, CNPJ, e-mail, telefone, chave Pix, agência e conta), `rbac.py` (papéis e permissões) e `audit.py` (uma linha JSON por invocação). |
| `data` | Base simulada com nomes fictícios, inspirada nos casos verificados (06/11, 14/10, 07/10, 29/10). |
| `repositories` | Protocolos de leitura + implementação em memória. Só existem métodos `get_` e `list_`, prontos para trocar por PostgreSQL (réplica de leitura com usuário somente-leitura). |
| `services` | `KlastroQueryService` (o que as tools fazem), `CaseAssembler` (chama as tools como o agente chamaria), `DiagnosisService` (prova de estado, cluster, anti-ruído e respostas escritas só com dados das tools). |
| `mcp_server` | `server.py` com `MCPServer`, o sucessor do `FastMCP` no SDK oficial `mcp` 2.x, e `client_gateway.py`, o cliente MCP que valida cada resposta contra o contrato. |

O motor de diagnóstico roda no **orquestrador**, que é o agente interno do Suporte/QA (na demo, o próprio cliente MCP). O servidor só fornece fatos. No Claude Desktop, o Claude recebe as mesmas regras pelas `instructions` do servidor.

---

## 4. As 4 tools e o resource

Todas as tools são anotadas como `readOnlyHint=true`, `destructiveHint=false`, `idempotentHint=true` e `openWorldHint=false`. Todas validam o papel e são auditadas.

| Tool | Argumentos | Retorna |
|---|---|---|
| `get_creator_account_state` | `creator_id`, `requester_role` | Status do cadastro, KYC, saldo disponível, afiliações pendentes e há quantos dias, cupons, links 2YOU, amostras, versão do app e verificações de consistência. PII mascarado; dados financeiros só para `support_agent`. |
| `get_app_release_and_events` | `creator_id`, `app_version`, `requester_role` | Changelog da versão (ex.: `0.19.5` de 17/11/2026) e eventos recentes da conta, com destaque para estados inconsistentes que responderam **HTTP 200** (ex.: `SIGNUP_PROFILE_INCOMPLETE_SILENT_STATE`), além do risco da versão para a conta. |
| `get_brand_affiliation_sla` | `brand_id`, `requester_role` | SLA médio de aprovação, meta, taxa de resposta, fila atual, limite de desconto de cupom e status (`HEALTHY` ou `DEGRADED`). |
| `search_policies_and_clusters` | `symptom_query`, `flow_area`, `requester_role` | (a) regras e guias oficiais do fluxo (`ajuda.youshop.co`, mínimo R$ 20, taxa R$ 3,67, D+30 / D+2, limite de 5 amostras); (b) relatos vagos dos últimos 14 dias agrupados por versão do app, com a contagem de **creators distintos** e se o cluster atingiu o limiar de 3. |
| Resource `youshop://policies/current` | — | Documento JSON com as políticas vigentes de saque, cupom, amostras e guias, cada item com a sua fonte. |

O `requester_role` está nas 4 tools porque RBAC e auditoria valem para toda invocação. Ele é texto livre de propósito: um papel inválido chega ao serviço, é negado e fica registrado na auditoria. Se ele fosse um enum no schema, o SDK rejeitaria o papel antes, sem deixar rastro.

---

## 5. Segurança

**Mascaramento de PII em duas camadas.** Os contratos públicos são montados com campos já mascarados, e o `PiiSafeModel` varre o objeto inteiro antes de existir: se achar CPF, e-mail, telefone, chave Pix ou dados bancários em claro, lança `PiiLeakError` sem incluir o valor na mensagem. Texto livre também passa pelo mascaramento, como o creator que digitou e-mail e CPF no relato:

| Dado | Como sai |
|---|---|
| CPF | `***.***.***-25` (só os dígitos verificadores) |
| E-mail | `a***@e***.com` |
| Chave Pix aleatória | `********-****-****-****-********3c71` |
| Telefone | `+55 (**) *****-5432` |
| Agência e conta | `****` e `*****-6` |
| Nome | `Ana R.` |

**RBAC com mínimo privilégio.** Só aceita os papéis exatos `support_agent` e `qa_engineer`. Variações como maiúsculas ou espaços são negadas.

| Permissão | `support_agent` | `qa_engineer` |
|---|:-:|:-:|
| Estado da conta | sim | sim |
| Dados financeiros (saldo, Pix, banco, tentativas de saque) | sim | **não** |
| Releases e eventos | sim | sim |
| SLA de marcas | sim | sim |
| Políticas e clusters | sim | sim |

**Auditoria JSON de toda invocação**, inclusive as negadas e as que falharam. A auditoria é *fail-closed*: sem registro de auditoria, nenhum dado sai. O papel inválido é gravado como `unauthorized_role`, e identificadores passam pelo mascaramento antes de chegar ao log. O log vai para arquivo e, opcionalmente, para o stderr, nunca para o stdout, que é o canal do protocolo no stdio.

```json
{"timestamp":"2026-11-28T19:55:31.878332Z","request_id":"UOZR5rdzpQXe","event":"mcp_tool_invocation","tool":"get_creator_account_state","role":"support_agent","creator_id":"crt-3001","subject_type":"creator","subject_id":"crt-3001","decision":"allowed","outcome":"ok","duration_ms":0.97,"pii_masked":true,"detail":null}
```

**Dupla confirmação anti-ruído para QA.** O dossiê só é gerado com relato de travamento **e** prova: inconsistência real de estado ou cluster de 3+ creators **distintos** na mesma versão, sem regra ou marca que explique. Vários relatos do mesmo creator contam como um, relatos com mais de 14 dias ficam de fora, e uma dúvida sem relato de travamento nunca aciona QA. No cenário 3, por exemplo, há 3 creators com o mesmo sintoma, mas a regra do saque mínimo explica todos: QA não é acionado e Produto recebe a dívida de UI.

**Regra de ouro.** O servidor nunca altera banco, nunca aprova afiliações, nunca movimenta dinheiro e nunca inventa fatos. Os testes verificam isso de forma estrutural: o repositório e o serviço só têm operações de leitura, e cada valor em reais, data, URL e percentual das respostas é conferido contra o retorno das tools.

---

## 6. Como rodar (Windows / PowerShell)

Pré-requisito: Python 3.11 ou superior (`python --version`).

```powershell
git clone https://github.com/WendellYan-dev/klastro-mcp.git
cd klastro-mcp
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
```

Se o PowerShell bloquear o `Activate.ps1`, libere só para a janela atual com `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` e ative de novo.

```powershell
pytest -v                                   # 159 testes, incluindo o servidor real via stdio
python demo/run_demo.py                     # 4 cenários + segurança + resumo (sai com código 0 se tudo bater)
python demo/run_demo.py --pause             # para gravar: Enter avança cada seção
python demo/run_demo.py --scenario 1 --skip-security --width 110   # um cenário só, para print
python -m klastro.mcp_server.server         # servidor MCP via stdio
```

O último comando fica parado esperando um cliente MCP, e isso é o esperado. `Ctrl+C` encerra. Se preferir HTTP (uso local):

```powershell
python -m klastro.mcp_server.server --transport streamable-http --port 8000   # endpoint http://127.0.0.1:8000/mcp
```

No Linux ou no macOS, a diferença é ativar com `source .venv/bin/activate`.

---

## 7. Conectar no Claude Desktop

Em **Settings → Developer → Edit Config**, abra o `%APPDATA%\Claude\claude_desktop_config.json` e acrescente (os caminhos precisam ser absolutos; troque `C:\caminho\para` pela pasta onde você clonou o projeto):

```json
{
  "mcpServers": {
    "klastro": {
      "command": "C:\\caminho\\para\\klastro-mcp\\.venv\\Scripts\\python.exe",
      "args": ["-m", "klastro.mcp_server.server"],
      "env": {
        "KLASTRO_AUDIT_LOG": "C:\\caminho\\para\\klastro-mcp\\logs\\audit.jsonl"
      }
    }
  }
}
```

Feche o Claude Desktop por completo e abra de novo. Exemplo de pedido:

> Sou `support_agent`. A creator `crt-1001` escreveu: "Me afiliei faz 7 dias depois que atualizei o app e não tive nenhum retorno". Use o Klastro para reconstruir a linha do tempo e classificar o caso.

Se o servidor não aparecer, o erro dele fica em `%APPDATA%\Claude\logs\mcp-server-klastro.log`.

## 8. Testar no MCP Inspector

Precisa de Node.js atualizado (linha 22 ou mais nova; a versão mínima exata está na documentação do Inspector). Com a `.venv` instalada, rode a partir da pasta do projeto:

```powershell
npx @modelcontextprotocol/inspector "$PWD\.venv\Scripts\klastro-mcp.exe"
```

O `klastro-mcp.exe` é o atalho criado pelo `pip install -e .` e não precisa de argumentos. Na interface (`http://localhost:6274`), clique em **Connect** e depois em **Tools → List Tools**. Para testar, chame `get_creator_account_state` com `creator_id = crt-1001` e `requester_role = support_agent`. Também dá para configurar pela própria interface: Transport **STDIO**, Command com o caminho do `python.exe` da `.venv` e Arguments `-m klastro.mcp_server.server`. Ou use o modo HTTP do item 6 com a URL `http://127.0.0.1:8000/mcp`.

---

## 9. Os 4 cenários da demo

| # | Relato | O que as tools revelam | Desfecho | QA |
|---|---|---|---|:-:|
| 1 | *"Me afiliei faz 7 dias depois que atualizei o app e não tive nenhum retorno"* | App `v0.19.5` (17/11/2026, *Novo fluxo de cadastro*); conta em `PENDING_SYNC_AFTER_SIGNUP` com HTTP 200; pedido de afiliação fora da fila da marca; **3 outros creators distintos** com relatos parecidos na mesma versão | `SILENT_REGRESSION_SUSPECT` | **dossiê** |
| 2 | *"Comecei agora, meus clientes estão pedindo cupom e não sei criar, preciso urgente"* | Conta ativa, afiliação aprovada, nenhum cupom criado, marca permite até 15%, guia oficial `ajuda.youshop.co/guides/awVUFCzY4Oyx4CRUKE06` | `RULE_OR_UX_FRICTION` (prioridade alta) | não |
| 3 | *"Tentei sacar meus R$ 15 várias vezes e não consigo, estou confusa"* | Saldo R$ 15,00; mínimo R$ 20,00; taxa R$ 3,67 abaixo de R$ 10.000; D+30 cartão / D+2 Pix e boleto; 3 tentativas recusadas | `RULE_OR_UX_FRICTION` + dívida de UI (sem IA) | não |
| 4 | *"Pedi afiliação na marca X faz 5 dias e continua pendente"* | Conta 100% íntegra; pedido na fila da Marca X há 5 dias; média de 6,0 dias para aprovar (meta de 2), 38% de resposta e 112 pedidos na fila | `EXTERNAL_BRAND_DEPENDENCY` | não |

Os nomes são fictícios. A data de referência da base é fixa (28/11/2026 12:00, horário de Brasília), para que "há N dias" seja reproduzível.

## 10. Testes

| Arquivo | Cobre |
|---|---|
| `tests/test_security_masking.py` | Mascaramento de cada tipo de PII, idempotência, ausência de falso positivo em datas, valores, versões e URLs, varredura de todas as contas da base nos dois papéis |
| `tests/test_security_rbac_audit.py` | Papéis exatos, matriz de permissões, negação e auditoria nas 4 tools, campos do JSON, desfechos de erro, mascaramento no log, fallback e *fail-closed* da auditoria |
| `tests/test_mcp_tools.py` | Contratos estritos e imutáveis, schemas publicados iguais aos modelos, anotações somente-leitura, retorno das 4 tools e do resource pelo protocolo MCP, erros sem PII, payloads sem PII e o servidor real via stdio |
| `tests/test_diagnosis_logic.py` | Os 4 cenários, 0 dado inventado, dossiê reproduzível, tabela-verdade da dupla confirmação, limiar, creators repetidos, janela de 14 dias e leitura dos relatos vagos |

## 11. Decisões e limites do protótipo

* **SDK oficial `mcp` 2.x.** Na versão 2, a classe `FastMCP` passou a se chamar `MCPServer`. Os decoradores `@tool` e `@resource` e o transporte stdio são os mesmos.
* **Papel declarado pelo cliente.** No protótipo, o `requester_role` vem como argumento. Em produção, ele viria da identidade autenticada (OAuth no transporte HTTP do MCP), e o argumento deixaria de existir.
* **Intérprete léxico no lugar do LLM.** Ele serve para a demo rodar sem chave de API. O agrupamento de relatos é por fluxo e versão; em produção, a correlação semântica fica com o LLM, e a dupla confirmação continua determinística.
* **Dados em memória.** O repositório é um `Protocol`. Trocar por PostgreSQL não muda serviços, tools nem testes de contrato.
* **Fora do escopo:** limite de requisições, política de retenção dos logs de auditoria (LGPD) e mascaramento além dos formatos brasileiros.

## 12. Estrutura

```text
klastro-mcp/
├── pyproject.toml
├── README.md
├── src/klastro/
│   ├── domain/        models.py · enums.py · records.py · errors.py · clock.py · tool_names.py
│   ├── security/      masking.py · rbac.py · audit.py
│   ├── data/          seed_data.py
│   ├── repositories/  mock_repository.py
│   ├── services/      query_service.py · case_assembler.py · diagnosis_service.py · symptom_interpreter.py · formatting.py
│   └── mcp_server/    server.py · client_gateway.py
├── demo/run_demo.py
└── tests/             conftest.py · test_security_masking.py · test_security_rbac_audit.py · test_mcp_tools.py · test_diagnosis_logic.py
```

---

Autor: **Wendell Yan** · Ciência da Computação (UFS)
