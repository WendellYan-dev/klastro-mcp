"""Garante que CPF, e-mail, telefone, chave Pix e dados bancários nunca saem em claro."""

from __future__ import annotations

import json
import re
from collections.abc import Callable

import pytest

from klastro.data.seed_data import load_seed_dataset
from klastro.domain.enums import FlowArea, UserRole
from klastro.domain.errors import PiiLeakError
from klastro.domain.models import CaseFile, ClusterReport
from klastro.domain.records import CreatorRecord
from klastro.security.masking import (
    JsonValue,
    find_pii,
    mask_account_number,
    mask_agency,
    mask_cpf,
    mask_email,
    mask_name,
    mask_pii,
    mask_pix_key,
    mask_text,
)
from klastro.services.query_service import KlastroQueryService

CaseBuilder = Callable[[str, str], CaseFile]


def _raw_pii_values(creator: CreatorRecord) -> list[str]:
    values = [creator.cpf, re.sub(r"\D", "", creator.cpf), creator.email, creator.phone, creator.pix_key]
    if creator.bank_account is not None:
        values += [creator.bank_account.account_number, f"agência {creator.bank_account.agency}"]
    return values


@pytest.mark.parametrize("cpf", ["529.982.247-25", "52998224725"])
def test_mask_cpf_keeps_only_check_digits(cpf: str) -> None:
    assert mask_cpf(cpf) == "***.***.***-25"


def test_mask_cpf_with_wrong_length_is_fully_redacted() -> None:
    assert mask_cpf("123") == "***********"


def test_mask_email_hides_user_and_domain() -> None:
    assert mask_email("joana.prado@exemplo.com.br") == "j***@e***.com.br"


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("ana.ribeiro@exemplo.com", "a***@e***.com"),
        ("31842607120", "***.***.***-20"),
        ("+5521998765432", "+55 (**) *****-5432"),
        ("7d3f1c2a-9b4e-4f6a-8c1d-2e5b9a0f3c71", "********-****-****-****-********3c71"),
        ("12345678000195", "**.***.***/****-95"),
    ],
)
def test_mask_pix_key_detects_key_type(key: str, expected: str) -> None:
    assert mask_pix_key(key) == expected


def test_bank_fields_and_names_are_reduced() -> None:
    assert mask_agency("0001") == "****"
    assert mask_account_number("4821377-2") == "*******-2"
    assert mask_name("Ana Paula Ribeiro") == "Ana R."


def test_mask_text_removes_every_kind_of_pii() -> None:
    raw = (
        "meu cpf 604.813.275-17, email joana.prado@exemplo.com, pix 7d3f1c2a-9b4e-4f6a-8c1d-2e5b9a0f3c71, "
        "tel (48) 99123-4567, agência 0001 conta 4821377-2, cnpj 12.345.678/0001-95"
    )
    masked = mask_text(raw)
    assert find_pii(raw)
    assert find_pii(masked) == ()
    assert "604.813.275-17" not in masked and "joana.prado@exemplo.com" not in masked


def test_mask_text_keeps_business_values_intact() -> None:
    text = (
        "v0.19.5 de 17/11/2026, saldo R$ 15,00, mínimo R$ 20,00, taxa R$ 3,67 abaixo de R$ 10.000,00, "
        "crt-1001, QA-0001, 2026-11-21T09:12:00-03:00, "
        "https://ajuda.youshop.co/guides/1f8dc0a7-058c-40b5-a83a-e1da83c8af4a"
    )
    assert mask_text(text) == text
    assert find_pii(text) == ()


def test_mask_text_is_idempotent() -> None:
    once = mask_text("cpf 52998224725 e email ana@exemplo.com")
    assert mask_text(once) == once


def test_mask_pii_masks_sensitive_keys_recursively() -> None:
    payload: JsonValue = {"cpf": "52998224725", "contato": {"email": "ana@exemplo.com"}, "notas": ["pix +5548991234567"]}
    masked = mask_pii(payload)
    assert find_pii(masked) == ()
    assert masked == {
        "cpf": "***.***.***-25",
        "contato": {"email": "a***@e***.com"},
        "notas": ["pix +55 (**) *****-4567"],
    }


def test_find_pii_reports_kind_and_path_but_never_the_value() -> None:
    findings = find_pii({"a": [{"b": "fale comigo em ana@exemplo.com"}]})
    assert [(item.kind, item.path) for item in findings] == [("email", "$.a[0].b")]
    assert "ana@exemplo.com" not in repr(findings)


def test_public_contract_refuses_raw_pii() -> None:
    with pytest.raises(PiiLeakError) as error:
        ClusterReport(
            report_id="rpt-x", creator_id="crt-x", app_version="0.19.5",
            reported_at=load_seed_dataset().reports[0].reported_at,
            excerpt="meu email é ana@exemplo.com", stuck_signal=True,
        )
    assert "ana@exemplo.com" not in str(error.value)


@pytest.mark.parametrize("role", [UserRole.SUPPORT_AGENT.value, UserRole.QA_ENGINEER.value])
def test_account_state_never_contains_seed_pii(query_service: KlastroQueryService, role: str) -> None:
    for creator in load_seed_dataset().creators:
        dumped = query_service.get_creator_account_state(creator.creator_id, role).model_dump_json()
        assert find_pii(json.loads(dumped)) == ()
        for value in _raw_pii_values(creator):
            assert value not in dumped


def test_cluster_excerpts_mask_pii_typed_by_creators(query_service: KlastroQueryService) -> None:
    result = query_service.search_policies_and_clusters(
        "cadastro travado depois da atualização", FlowArea.SIGNUP_AFFILIATION, UserRole.QA_ENGINEER.value
    )
    dumped = result.model_dump_json()
    assert "joana.prado@exemplo.com" not in dumped and "604.813.275-17" not in dumped
    assert "j***@e***.com" in dumped


def test_full_case_file_is_free_of_pii(build_case: CaseBuilder) -> None:
    case = build_case("crt-1001", "meu cpf é 529.982.247-25 e me afiliei faz 7 dias e não tive retorno")
    assert find_pii(json.loads(case.model_dump_json())) == ()
    assert "529.982.247-25" not in case.report.text
