from httpx import AsyncClient

from tests import test_configuracao_voz_api

# Mesmo idioma de fixtures dos outros testes de API: reaproveita o app e o
# cliente autenticado sem reimportar os nomes (evita sombrear os parâmetros).
aplicativo = test_configuracao_voz_api.aplicativo
cliente = test_configuracao_voz_api.cliente
fabrica = test_configuracao_voz_api.fabrica


async def test_lista_cria_identidades_padrao(cliente: AsyncClient) -> None:
    response = await cliente.get("/agentes")
    assert response.status_code == 200
    assert {a["tipo"] for a in response.json()} == {"estudo", "roteador"}


async def test_agendamento_exige_agente(cliente: AsyncClient) -> None:
    response = await cliente.post("/sessoes", json={"data_agendada": "2026-09-11T12:00:00Z"})
    assert response.status_code == 422


async def test_agente_arquivado_nao_pode_ser_agendado(cliente: AsyncClient) -> None:
    created = await cliente.post(
        "/agentes", json={"nome": "Ana", "identificador": "ana", "idioma": "en"}
    )
    assert created.status_code == 201
    agente_id = created.json()["id"]
    archived = await cliente.delete(f"/agentes/{agente_id}")
    assert archived.status_code == 204
    response = await cliente.post(
        "/sessoes", json={"agente_id": agente_id, "data_agendada": "2026-09-11T12:00:00Z"}
    )
    assert response.status_code == 409


async def test_idioma_com_historico_nao_muda(cliente: AsyncClient) -> None:
    created = await cliente.post(
        "/agentes", json={"nome": "Ana", "identificador": "ana", "idioma": "en"}
    )
    assert created.status_code == 201
    agente_id = created.json()["id"]
    scheduled = await cliente.post(
        "/sessoes", json={"agente_id": agente_id, "data_agendada": "2026-09-11T12:00:00Z"}
    )
    assert scheduled.status_code == 201
    response = await cliente.patch(f"/agentes/{agente_id}", json={"idioma": "es"})
    assert response.status_code == 409
