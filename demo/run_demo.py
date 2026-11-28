"""Demo ponta a ponta do Klastro: cliente MCP real conversando com o servidor MCP real via stdio.

Uso:
    python demo/run_demo.py                     # 4 cenários + segurança + resumo
    python demo/run_demo.py --pause             # espera Enter entre as seções (bom para gravar)
    python demo/run_demo.py --scenario 1 --skip-security --width 110
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import os
import sys
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if importlib.util.find_spec("klastro") is None:
    sys.path.insert(0, str(ROOT / "src"))

from mcp import types
from mcp.client import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from rich import box
from rich.console import Console, Group, RenderableType
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

from klastro.data.seed_data import REFERENCE_NOW, SCENARIOS, DemoScenario, load_seed_dataset
from klastro.domain.enums import DiagnosisCategory, FlowArea, RouteTarget, UserRole
from klastro.domain.models import (
    BrandSignal,
    CaseFile,
    CreatorState,
    DiagnosisResult,
    DoubleConfirmation,
    QaDossier,
    UxDebt,
)
from klastro.domain.records import CreatorRecord
from klastro.domain.tool_names import POLICY_RESOURCE_URI
from klastro.mcp_server.client_gateway import McpToolGateway, ToolCallError, ToolCallTrace
from klastro.security.audit import AuditEvent
from klastro.security.masking import find_pii
from klastro.services.case_assembler import CaseAssembler
from klastro.services.diagnosis_service import DiagnosisService
from klastro.services.formatting import format_brl, format_date, format_datetime, join_names
from klastro.services.symptom_interpreter import LexicalSymptomInterpreter

ROLE = UserRole.SUPPORT_AGENT.value
PII_SAMPLE_REPORT = "rpt-003"
FINANCIAL_SAMPLE_CREATOR = "crt-3001"

CATEGORY_STYLE = {
    DiagnosisCategory.RULE_OR_UX_FRICTION: "cyan",
    DiagnosisCategory.EXTERNAL_BRAND_DEPENDENCY: "yellow",
    DiagnosisCategory.SILENT_REGRESSION_SUSPECT: "red",
}
ROUTE_LABEL = {
    RouteTarget.SUPPORT: "Atendimento",
    RouteTarget.PRODUCT: "Produto",
    RouteTarget.COMMERCIAL: "Comercial",
    RouteTarget.QA: "QA",
}


@dataclass(frozen=True, slots=True)
class DemoOptions:
    """Opções de execução da demo."""

    scenarios: tuple[int, ...]
    pause: bool
    delay: float
    width: int | None
    evidence_rows: int
    skip_security: bool

    async def wait(self, console: Console) -> None:
        """Dá o ritmo entre as seções, para print ou gravação."""
        if self.pause:
            await asyncio.to_thread(console.input, Text("  Enter para continuar ", style="dim"))
        elif self.delay > 0:
            await asyncio.sleep(self.delay)


@dataclass(frozen=True, slots=True)
class DemoPaths:
    """Arquivos gerados pela demo."""

    audit_log: Path
    server_log: Path

    @classmethod
    def fresh(cls, root: Path) -> DemoPaths:
        """Começa a demo com a auditoria zerada."""
        logs = root / "logs"
        logs.mkdir(exist_ok=True)
        paths = cls(audit_log=logs / "demo-audit.jsonl", server_log=logs / "demo-server.log")
        paths.audit_log.write_text("", encoding="utf-8")
        return paths


@dataclass(frozen=True, slots=True)
class ScenarioRun:
    """Um cenário executado ponta a ponta."""

    scenario: DemoScenario
    case: CaseFile
    result: DiagnosisResult
    traces: tuple[ToolCallTrace, ...]

    @property
    def matches(self) -> bool:
        """O desfecho bate com o esperado no briefing."""
        return (
            self.result.category is self.scenario.expected_category
            and self.result.qa_alert is self.scenario.expected_qa_alert
        )


@dataclass(frozen=True, slots=True)
class SecurityShowcase:
    """Provas de segurança coletadas pelo protocolo MCP."""

    denied_message: str
    qa_view: CreatorState
    support_view: CreatorState
    masked_excerpt: str


def text(value: object, style: str = "") -> Text:
    """Texto literal: nunca interpreta colchetes como marcação do rich."""
    return Text(str(value), style=style)


def flag(value: bool, *, alarm: bool = False) -> Text:
    """SIM/NÃO com cor: vermelho só quando o SIM é alarme."""
    if value:
        return text("SIM", "bold red" if alarm else "bold")
    return text("NÃO", "green" if alarm else "dim")


def creators(count: int) -> str:
    """Singular e plural de creator."""
    return f"{count} creator" if count == 1 else f"{count} creators"


def shorten(value: str, limit: int = 36) -> str:
    """Encurta argumentos longos na tabela de chamadas."""
    return value if len(value) <= limit else value[: limit - 1] + "…"


def server_parameters(paths: DemoPaths) -> StdioServerParameters:
    """O mesmo comando que o Claude Desktop usaria: `python -m klastro.mcp_server.server`."""
    python_path = os.pathsep.join(filter(None, [str(ROOT / "src"), os.environ.get("PYTHONPATH")]))
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "klastro.mcp_server.server"],
        env={
            "PYTHONPATH": python_path,
            "KLASTRO_AUDIT_LOG": str(paths.audit_log),
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        },
        cwd=ROOT,
    )


@asynccontextmanager
async def mcp_session(
    paths: DemoPaths,
) -> AsyncIterator[tuple[ClientSession, types.InitializeResult, types.ListToolsResult, int]]:
    """Sobe o servidor em outro processo e abre a sessão MCP."""
    with paths.server_log.open("w", encoding="utf-8") as errlog:
        async with stdio_client(server_parameters(paths), errlog=errlog) as (read, write), ClientSession(
            read, write
        ) as session:
            initialized = await session.initialize()
            tools = await session.list_tools()
            resources = await session.list_resources()
            yield session, initialized, tools, len(resources.resources)


async def run_scenario(
    scenario: DemoScenario, assembler: CaseAssembler, diagnosis: DiagnosisService, gateway: McpToolGateway
) -> ScenarioRun:
    """Monta o caso pelas tools e aplica o motor de diagnóstico."""
    gateway.clear_traces()
    case = await assembler.assemble(
        creator_id=scenario.creator_id, report_text=scenario.report_text, received_at=scenario.received_at
    )
    return ScenarioRun(scenario, case, diagnosis.diagnose(case), tuple(gateway.traces))


async def collect_security(gateway: McpToolGateway) -> SecurityShowcase:
    """Chama as tools com papéis diferentes para mostrar RBAC e mascaramento."""
    try:
        await gateway.get_creator_account_state("crt-1001", "marketing")
        denied = "o servidor não negou o acesso"
    except ToolCallError as error:
        denied = error.message.split(": ", 1)[-1]
    qa_view = await gateway.get_creator_account_state(FINANCIAL_SAMPLE_CREATOR, UserRole.QA_ENGINEER.value)
    support_view = await gateway.get_creator_account_state(FINANCIAL_SAMPLE_CREATOR, ROLE)
    search = await gateway.search_policies_and_clusters(
        "cadastro travado depois da atualização", FlowArea.SIGNUP_AFFILIATION, UserRole.QA_ENGINEER.value
    )
    excerpt = next(
        report.excerpt for cluster in search.clusters for report in cluster.reports
        if report.report_id == PII_SAMPLE_REPORT
    )
    return SecurityShowcase(denied, qa_view, support_view, excerpt)


def render_header(initialized: types.InitializeResult, tools: types.ListToolsResult, resources: int) -> Panel:
    """Abertura: o que é, com o que está conectado e de onde vêm os dados."""
    read_only = sum(1 for tool in tools.tools if tool.annotations and tool.annotations.read_only_hint)
    info = initialized.server_info
    body = Group(
        text("Diagnóstico de travamentos silenciosos entre Atendimento ao Creator e QA", "bold"),
        Text.assemble(
            ("Servidor MCP real via stdio: ", "dim"), f"{info.name} {info.version}",
            ("  ·  ", "dim"), f"{read_only}/{len(tools.tools)} tools somente-leitura",
            ("  ·  ", "dim"), f"{resources} resource",
        ),
        text("  ".join(tool.name for tool in tools.tools), "cyan"),
        text(POLICY_RESOURCE_URI, "cyan"),
        Text.assemble(
            ("Base simulada com nomes fictícios, inspirada em casos reais  ·  referência ", "dim"),
            format_datetime(REFERENCE_NOW),
        ),
        text("Sem chave de API: o relato é lido localmente e a classificação segue regras determinísticas.", "dim"),
    )
    return Panel(body, title=text("Klastro", "bold magenta"), title_align="left", border_style="magenta",
                 box=box.ROUNDED, padding=(1, 2))


def render_report(run: ScenarioRun) -> Panel:
    """Relato vago como chegou ao atendimento."""
    body = Group(
        text(f"“{run.case.report.text}”", "italic"),
        Text.assemble(
            ("creator ", "dim"), run.case.state.creator_id, ("  ·  app ", "dim"), f"v{run.case.state.app_version}",
            ("  ·  ", "dim"), (run.scenario.inspired_by, "dim"),
        ),
    )
    return Panel(body, title="Relato que chegou ao atendimento", title_align="left", border_style="bright_black",
                 padding=(0, 1))


def describe_arguments(trace: ToolCallTrace) -> str:
    """Argumentos da chamada, sem repetir o papel."""
    shown = [f"{key}={shorten(value)}" for key, value in trace.arguments if key != "requester_role"]
    return "  ".join(shown) or "leitura do resource"


def render_calls(traces: Sequence[ToolCallTrace]) -> Table:
    """Linha do tempo das chamadas MCP do cenário."""
    table = Table(title=text(f"Chamadas MCP somente-leitura  ·  papel {ROLE}", "bold"), title_justify="left",
                  box=box.SIMPLE_HEAD, expand=True, pad_edge=False)
    table.add_column("#", justify="right", style="dim", width=2)
    table.add_column("Tool / resource", style="cyan", no_wrap=True)
    table.add_column("Argumentos", overflow="fold")
    table.add_column("ms", justify="right", style="dim", no_wrap=True)
    table.add_column("Status", justify="center", no_wrap=True)
    for index, trace in enumerate(traces, start=1):
        status = text("OK", "bold green") if trace.ok else text("ERRO", "bold red")
        table.add_row(str(index), trace.name, text(describe_arguments(trace)), f"{trace.duration_ms:.1f}", status)
    return table


def render_diagnosis(result: DiagnosisResult) -> Panel:
    """Desfecho único do caso."""
    color = CATEGORY_STYLE[result.category]
    routes = " + ".join(ROUTE_LABEL[route] for route in result.routes)
    body = Group(
        text(result.category.value, f"bold {color}"),
        text(result.headline),
        text(""),
        Text.assemble(("Rotas: ", "dim"), routes),
        Text.assemble(("Prioridade no atendimento: ", "dim"), result.support_priority,
                      ("   Alerta para QA: ", "dim"), flag(result.qa_alert, alarm=True)),
    )
    return Panel(body, title=text(f"Diagnóstico · {result.case_id}"), title_align="left", border_style=color,
                 padding=(0, 1))


def render_confirmation(confirmation: DoubleConfirmation, app_version: str) -> Panel:
    """A regra anti-ruído, aberta para quem estiver olhando."""
    rows = Table.grid(padding=(0, 2))
    rows.add_column(style="dim", no_wrap=True)
    rows.add_column()
    rows.add_row("Relato de travamento", flag(confirmation.stuck_report))
    rows.add_row("Inconsistência de estado", flag(confirmation.state_inconsistency))
    rows.add_row(f"Cluster na v{app_version}", text(creators(confirmation.cluster_distinct_creators)))
    rows.add_row("Limiar do cluster", text(creators(confirmation.cluster_threshold)))
    rows.add_row("Explicado por regra", flag(confirmation.explained_by_rule))
    rows.add_row("Explicado por marca", flag(confirmation.explained_by_brand))
    allowed = confirmation.qa_dossier_allowed
    decision = text("Dossiê para QA liberado", "bold red") if allowed else text("QA não acionado", "bold green")
    return Panel(Group(rows, decision), title="Dupla confirmação (anti-ruído)", title_align="left",
                 border_style="red" if allowed else "green", padding=(0, 1))


def render_verdict(run: ScenarioRun) -> Table:
    """Diagnóstico e dupla confirmação lado a lado."""
    grid = Table.grid(expand=True, padding=(0, 1))
    grid.add_column(ratio=3)
    grid.add_column(ratio=2)
    grid.add_row(render_diagnosis(run.result), render_confirmation(run.result.confirmation, run.case.state.app_version))
    return grid


def render_evidence(result: DiagnosisResult, limit: int) -> Table:
    """Cada fato usado na resposta, com a tool de origem."""
    table = Table(title=text("Evidências  ·  0 dado inventado: cada fato veio de uma tool", "bold"),
                  title_justify="left", box=box.SIMPLE_HEAD, expand=True, pad_edge=False)
    table.add_column("Fonte", style="cyan", no_wrap=True)
    table.add_column("Fato", overflow="fold")
    for evidence in result.evidence[:limit]:
        table.add_row(evidence.source, text(evidence.fact))
    hidden = len(result.evidence) - limit
    if hidden > 0:
        table.add_row("", text(f"+ {hidden} evidência(s) no resultado completo", "dim"))
    return table


def render_reply(result: DiagnosisResult) -> Panel:
    """Mensagem pronta para o atendente revisar e enviar."""
    return Panel(text(result.agent_reply), title="Resposta pronta para o atendente", title_align="left",
                 border_style="blue", padding=(0, 1))


def render_dossier(dossier: QaDossier) -> Panel:
    """Dossiê técnico reproduzível para QA."""
    rows = Table.grid(padding=(0, 2))
    rows.add_column(style="dim", no_wrap=True)
    rows.add_column(overflow="fold")
    rows.add_row("Versão", text(f"v{dossier.app_version} de {format_date(dossier.release_date)}: "
                                f"{join_names(list(dossier.release_changelog))}"))
    rows.add_row("Passo travado", text(dossier.stuck_step))
    rows.add_row("Estado inconsistente", text("\n".join(dossier.inconsistent_state) or "nenhum"))
    rows.add_row("Reprodução", text("\n".join(
        f"{index}. {step}" for index, step in enumerate(dossier.reproduction_steps, start=1))))
    distinct = len({report.creator_id for report in dossier.correlated_reports})
    rows.add_row("Relatos correlacionados",
                 text(f"{len(dossier.correlated_reports)} relatos de {distinct} outros creators distintos"))
    for report in dossier.correlated_reports[:4]:
        rows.add_row("", text(f"{report.creator_id} · {format_datetime(report.reported_at)} · “{report.excerpt}”",
                              "italic"))
    title = text(f"Dossiê técnico reproduzível para QA · {dossier.dossier_id} · prioridade {dossier.priority}")
    return Panel(rows, title=title, title_align="left", border_style="red", padding=(0, 1))


def render_ux_debt(debt: UxDebt) -> Panel:
    """Melhoria registrada para Produto."""
    body = Group(
        text(debt.title, "bold"),
        text(debt.recommendation),
        Text.assemble(("Precisa de IA: ", "dim"), flag(debt.needs_ai), ("   Creators com o mesmo sinal: ", "dim"),
                      str(debt.affected_creators_signal)),
    )
    return Panel(body, title="Dívida de UX registrada para Produto", title_align="left", border_style="cyan",
                 padding=(0, 1))


def render_brand_signal(signal: BrandSignal) -> Panel:
    """Sinalização para Comercial e Relacionamento com a marca."""
    body = Group(
        text(signal.message),
        Text.assemble(("Rota: ", "dim"), "Comercial / Relacionamento com a marca",
                      ("   Alerta para QA: ", "dim"), flag(False, alarm=True)),
    )
    return Panel(body, title=text(f"Sinal para Comercial · {signal.brand_name}"), title_align="left",
                 border_style="yellow", padding=(0, 1))


def render_outcome(result: DiagnosisResult) -> RenderableType | None:
    """O artefato que o desfecho gera para o time certo."""
    if result.qa_dossier is not None:
        return render_dossier(result.qa_dossier)
    if result.ux_debt is not None:
        return render_ux_debt(result.ux_debt)
    if result.brand_signal is not None:
        return render_brand_signal(result.brand_signal)
    return None


def render_scenario(run: ScenarioRun, evidence_rows: int) -> Group:
    """Tela completa de um cenário."""
    parts: list[RenderableType] = [
        Rule(text(f" Cenário {run.scenario.number} · {run.scenario.title} ", "bold"), style="magenta"),
        render_report(run),
        render_calls(run.traces),
        render_verdict(run),
        render_evidence(run.result, evidence_rows),
        render_reply(run.result),
    ]
    outcome = render_outcome(run.result)
    if outcome is not None:
        parts.append(outcome)
    return Group(*parts)


def describe_financial(state: CreatorState) -> str:
    """O que cada papel enxerga dos dados financeiros."""
    if not state.financial_data_visible:
        return f"saldo oculto · Pix {state.pix_key_masked} · dados bancários ocultos"
    balance = format_brl(state.available_balance) if state.available_balance is not None else "indisponível"
    bank = state.bank_account
    bank_text = f"{bank.bank_name}, ag. {bank.agency}, conta {bank.account}" if bank else "sem conta bancária"
    return f"saldo {balance} · Pix {state.pix_key_masked} · {bank_text}"


def read_audit(path: Path) -> list[AuditEvent]:
    """Linhas de auditoria gravadas pelo servidor."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    return [AuditEvent.model_validate_json(line) for line in lines if line.strip()]


def render_audit(events: Sequence[AuditEvent], path: Path, limit: int = 6) -> Group:
    """Últimas linhas da auditoria e uma linha JSON crua."""
    table = Table(title=text(f"Auditoria JSON de toda invocação  ·  {path.relative_to(ROOT)}  ·  últimas {limit}",
                             "bold"), title_justify="left", box=box.SIMPLE_HEAD, expand=True, pad_edge=False)
    for column in ("hora", "tool / resource", "papel", "creator_id", "decisão", "desfecho", "ms"):
        table.add_column(column, no_wrap=column != "tool / resource", overflow="fold")
    for event in events[-limit:]:
        decision_style = "green" if event.decision == "allowed" else "bold red"
        table.add_row(
            event.timestamp.astimezone().strftime("%H:%M:%S"), text(event.tool, "cyan"), text(event.role),
            text(event.creator_id or "-"), text(event.decision, decision_style), text(event.outcome),
            f"{event.duration_ms:.2f}",
        )
    raw = Panel(text(events[-1].model_dump_json() if events else "{}", "dim"), title="Linha crua", title_align="left",
                border_style="bright_black", padding=(0, 1))
    return Group(table, raw)


def render_security(showcase: SecurityShowcase, events: Sequence[AuditEvent], audit_path: Path) -> Group:
    """RBAC, mínimo privilégio, mascaramento e auditoria, todos pelo protocolo MCP."""
    rbac = Table(title=text("RBAC e mínimo privilégio", "bold"), title_justify="left", box=box.SIMPLE_HEAD,
                 expand=True, pad_edge=False)
    rbac.add_column("Quem consulta", style="cyan", no_wrap=True)
    rbac.add_column("Acesso", no_wrap=True)
    rbac.add_column("O que volta", overflow="fold")
    rbac.add_row("papel marketing", text("NEGADO", "bold red"), text(showcase.denied_message))
    rbac.add_row(f"qa_engineer · {FINANCIAL_SAMPLE_CREATOR}", text("PERMITIDO", "green"),
                 text(describe_financial(showcase.qa_view)))
    rbac.add_row(f"support_agent · {FINANCIAL_SAMPLE_CREATOR}", text("PERMITIDO", "green"),
                 text(describe_financial(showcase.support_view)))
    masking = Panel(
        Group(text("O creator digitou e-mail e CPF no relato. É assim que o texto sai das tools:", "dim"),
              text(f"“{showcase.masked_excerpt}”", "italic")),
        title="Mascaramento de PII", title_align="left", border_style="green", padding=(0, 1),
    )
    return Group(Rule(text(" Segurança na prática ", "bold"), style="magenta"), rbac, masking,
                 render_audit(events, audit_path))


def raw_pii_values(creators: Sequence[CreatorRecord]) -> set[str]:
    """Valores sensíveis da base, para provar que nenhum saiu em claro."""
    values: set[str] = set()
    for creator in creators:
        values |= {creator.cpf, creator.cpf.replace(".", "").replace("-", ""), creator.email, creator.phone,
                   creator.pix_key, creator.legal_name}
        if creator.bank_account is not None:
            values.add(creator.bank_account.account_number)
    return values


def scan_for_leaks(payloads: Sequence[str], paths: DemoPaths, console_text: str) -> list[str]:
    """Varre tudo o que saiu do servidor e tudo o que a demo mostrou."""
    raw_values = raw_pii_values(load_seed_dataset().creators)
    sources = {
        "payloads MCP": "\n".join(payloads),
        "auditoria": paths.audit_log.read_text(encoding="utf-8") if paths.audit_log.exists() else "",
        "log do servidor": paths.server_log.read_text(encoding="utf-8", errors="replace") if paths.server_log.exists() else "",
        "saída da demo": console_text,
    }
    return [name for name, content in sources.items()
            if find_pii(content) or any(value in content for value in raw_values)]


def render_summary(runs: Sequence[ScenarioRun], leaks: Sequence[str], audited: int, scanned: int) -> Group:
    """Placar final, para fechar o vídeo."""
    table = Table(box=box.SIMPLE_HEAD, expand=True, pad_edge=False)
    for column in ("Cenário", "Esperado", "Obtido", "QA", "Resultado"):
        table.add_column(column, no_wrap=column != "Cenário")
    for run in runs:
        table.add_row(
            text(f"{run.scenario.number} · {run.scenario.title}"),
            text(run.scenario.expected_category.value, "dim"),
            text(run.result.category.value, CATEGORY_STYLE[run.result.category]),
            flag(run.result.qa_alert, alarm=True),
            text("OK", "bold green") if run.matches else text("FALHOU", "bold red"),
        )
    correct = sum(run.matches for run in runs)
    leak_text = ("0 PII em claro", "bold green") if not leaks else (f"PII em claro em: {', '.join(leaks)}", "bold red")
    verdict = Text.assemble(
        (f"{correct}/{len(runs)} cenários corretos", "bold green" if correct == len(runs) else "bold red"),
        ("  ·  ", "dim"), leak_text,
        ("  ·  ", "dim"), f"{audited} invocações MCP auditadas em JSON",
    )
    scope = text(f"Varredura de PII: {scanned} payloads MCP, arquivo de auditoria, log do servidor e toda a saída "
                 "desta demo.", "dim")
    return Group(Rule(text(" Resumo ", "bold"), style="magenta"), table, verdict, scope)


async def run_demo(options: DemoOptions, console: Console) -> int:
    """Executa a demo inteira e devolve o código de saída."""
    paths = DemoPaths.fresh(ROOT)
    selected = [item for item in SCENARIOS if not options.scenarios or item.number in options.scenarios]
    async with mcp_session(paths) as (session, initialized, tools, resources):
        gateway = McpToolGateway(session)
        interpreter = LexicalSymptomInterpreter()
        assembler = CaseAssembler(gateway, interpreter, requester_role=ROLE)
        diagnosis = DiagnosisService()
        console.print(render_header(initialized, tools, resources))
        runs: list[ScenarioRun] = []
        for scenario in selected:
            await options.wait(console)
            runs.append(await run_scenario(scenario, assembler, diagnosis, gateway))
            console.print(render_scenario(runs[-1], options.evidence_rows))
        if not options.skip_security:
            await options.wait(console)
            showcase = await collect_security(gateway)
            console.print(render_security(showcase, read_audit(paths.audit_log), paths.audit_log))
        payloads = list(gateway.raw_payloads)
    leaks = scan_for_leaks(payloads, paths, console.export_text(clear=False))
    console.print(render_summary(runs, leaks, audited=len(read_audit(paths.audit_log)), scanned=len(payloads)))
    return 0 if all(run.matches for run in runs) and not leaks else 1


def parse_args(argv: Sequence[str] | None = None) -> DemoOptions:
    """Lê as opções da linha de comando."""
    parser = argparse.ArgumentParser(description="Demo do Klastro: cliente MCP real + servidor MCP real via stdio.")
    parser.add_argument("--scenario", type=int, action="append", choices=(1, 2, 3, 4),
                        help="Roda só o cenário informado (pode repetir).")
    parser.add_argument("--pause", action="store_true", help="Espera Enter entre as seções.")
    parser.add_argument("--delay", type=float, default=0.0, help="Segundos de pausa entre as seções.")
    parser.add_argument("--width", type=int, default=None, help="Largura fixa da saída, por exemplo 110.")
    parser.add_argument("--evidence", type=int, default=5, help="Quantas evidências mostrar por cenário.")
    parser.add_argument("--skip-security", action="store_true", help="Pula a seção de segurança.")
    args = parser.parse_args(argv)
    return DemoOptions(
        scenarios=tuple(args.scenario or ()), pause=args.pause, delay=args.delay, width=args.width,
        evidence_rows=args.evidence, skip_security=args.skip_security,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Ponto de entrada da demo."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(errors="replace")
    options = parse_args(argv)
    console = Console(record=True, width=options.width, highlight=False)
    try:
        return asyncio.run(run_demo(options, console))
    except KeyboardInterrupt:
        console.print(text("Demo interrompida.", "dim"))
        return 130
    except Exception as error:
        console.print(Panel(text(f"{type(error).__name__}: {error}"), title="Não consegui concluir a demo",
                            title_align="left", border_style="red"))
        console.print(text("Veja logs/demo-server.log para o erro do servidor MCP.", "dim"))
        return 2


if __name__ == "__main__":
    sys.exit(main())
