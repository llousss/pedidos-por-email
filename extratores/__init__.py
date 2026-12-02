"""Escolhe o extrator: primeiro o de layout fixo do remetente, depois a IA como reserva."""
from . import delta_xlsx, beta_sap, ia_livre, alfa_ot

FIXOS = {m.NOME: m for m in (alfa_ot, beta_sap, delta_xlsx)}


def extrair(msg, remetente_cfg):
    """(nome_do_extrator, cargas, avisos). Levanta exceção só se nenhum extrator puder rodar."""
    avisos = []
    preferido = FIXOS.get((remetente_cfg or {}).get('extrator'))
    candidatos = [preferido] if preferido else []
    candidatos += [m for m in FIXOS.values() if m is not preferido]
    for modulo in candidatos:
        if not modulo.reconhece(msg):
            continue
        cargas, avisos_modulo = modulo.extrair(msg)
        if cargas:
            return modulo.NOME, cargas, avisos_modulo
        avisos += avisos_modulo
    if not ia_livre.disponivel():
        raise RuntimeError('Layout não reconhecido e a IA não está configurada (GOOGLE_PROJECT_ID).')
    cargas, avisos_ia = ia_livre.extrair(msg)
    return ia_livre.NOME, cargas, avisos + avisos_ia
