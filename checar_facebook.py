"""Percorre as telas do Facebook que o bot usa e diz o que mudou de nome. NÃO publica, não envia mensagem e não exclui.

Rodar com o Chrome do bot fechado e já logado:
    python checar_facebook.py            (Marketplace: anunciar e comprar)
    python checar_facebook.py pagina     (post pela Página; troca de perfil e volta)
Linha com "MUDOU" = ajustar o rótulo no código. As opções de cada lista saem no fim, para copiar."""
import re
import struct
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from playwright.sync_api import sync_playwright  # noqa: E402

import config  # noqa: E402
import mensagem  # noqa: E402
import venda.sites.site_facebook as fb  # noqa: E402
import venda.sites.site_facebook_pagina as fbp  # noqa: E402
from navegador import abrir_navegador  # noqa: E402

VEICULO = {"id": "ensaio", "titulo": "ENSAIO", "marca": "GM - Chevrolet", "modelo": "ONIX", "versao": "LTZ 1.4", "ano": "2017",
           "km": "65000", "preco": "55000", "cor": "Prata", "combustivel": "Flex", "cambio": "Automático", "portas": "4",
           "opcionais": "Ar-condicionado", "carroceria": "Hatch", "fotos": ["ensaio"]}
# o que o formulário tem e o bot deixa para a pessoa (ou nunca marca, como a promoção paga)
FORA_DO_BOT = {"Pesquisar no Facebook", "Localização", "Cor interna", "Condição do veículo", "Esse veículo não tem pendências.",
               "Promover classificado após publicar", "Adicionar rótulo de IA"}
DO_BOT = {"Tipo de veículo", "Ano", "Fabricante", "Modelo", "Quilometragem", "Preço", "Estilo da carroceria", "Cor externa",
          "Tipo de combustível", "Câmbio", "Descrição"}
JS_CAMPOS = r"""() => { const t = e => (e.innerText || '').replace(/\s+/g, ' ').trim();
  return [...document.querySelectorAll('[role=combobox], input:not([type=file]):not([type=search]), textarea')].filter(e => e.getBoundingClientRect().width)
    .map(e => e.getAttribute('aria-label') || (e.getAttribute('aria-labelledby') || '').split(' ').map(i => document.getElementById(i)).filter(Boolean).map(t).join(' ') || t(e.closest('label') || e)) }"""
mudou = []


def checar(ok, texto):
    print(("  OK    " if ok else "  MUDOU ") + texto)
    if not ok:
        mudou.append(texto)


def visivel(pagina, seletores):
    return any(pagina.locator(s).locator("visible=true").count() for s in seletores)


def foto():
    """PNG liso de 800x600, para o formulário aceitar sem subir foto de ninguém."""
    def bloco(tipo, dados):
        return struct.pack(">I", len(dados)) + tipo + dados + struct.pack(">I", zlib.crc32(tipo + dados))
    caminho = Path(tempfile.gettempdir()) / "mbot_ensaio.png"
    caminho.write_bytes(b"\x89PNG\r\n\x1a\n" + bloco(b"IHDR", struct.pack(">IIBBBBB", 800, 600, 8, 2, 0, 0, 0))
                        + bloco(b"IDAT", zlib.compress((b"\0" + b"\x90\x90\xa0" * 800) * 600)) + bloco(b"IEND", b""))
    return str(caminho)


def _enviar_foto(pagina, veiculo, seletores, maximo=8):
    achou = next((s for s in seletores if pagina.locator(s).count()), None)
    checar(achou, "campo de fotos")
    if achou:
        pagina.locator(achou).first.set_input_files(foto())


def anunciar(pagina):
    print("[anunciar no Marketplace]")
    site = fb.SiteFacebook()
    site.abrir_novo_anuncio(pagina)
    site.preencher(pagina, VEICULO)
    campos = set(pagina.evaluate(JS_CAMPOS)) - {""}
    for nome in sorted(DO_BOT):
        checar(nome in campos, f"campo '{nome}'")
    print("  campos que o bot não conhece:", sorted(campos - DO_BOT - FORA_DO_BOT) or "nenhum")

    listas = {}
    for nome in ("Tipo de veículo", "Fabricante", "Estilo da carroceria", "Cor externa", "Cor interna", "Condição do veículo",
                 "Tipo de combustível", "Câmbio"):
        combo = pagina.locator(f'role=combobox[name="{nome}"]').first
        if combo.count():
            combo.click()
            pagina.wait_for_timeout(600)
            listas[nome] = pagina.evaluate(fb._JS_OPCOES)
            pagina.keyboard.press("Escape")
            pagina.wait_for_timeout(250)
    cambios = {v: fb._opcoes_cambio(v) for v in ("Manual", "Automático", "CVT")}
    for nome, tabela in (("Cor externa", fb.CORES_FB), ("Tipo de combustível", fb.COMBUSTIVEL_FB), ("Câmbio", cambios),
                         ("Estilo da carroceria", {k: [v] for k, v in fb.CARROCERIA_FB.items()})):
        sem = [v for v, rotulos in tabela.items() if not fb._casar_opcao(listas.get(nome, []), rotulos)]
        checar(not sem, f"opções de '{nome}'" + (f": sem par no Facebook {sem}" if sem else ""))

    avancar = pagina.locator('role=button[name="Avançar"]').first
    checar(not visivel(pagina, fb.SEL_PUBLICAR), "nada na 1ª tela se confunde com o botão de publicar")
    checar(avancar.count() and avancar.get_attribute("aria-disabled") != "true", "Avançar liberado com o que o bot preencheu")
    avancar.click()
    pagina.wait_for_timeout(3500)
    checar(visivel(pagina, fb.SEL_PUBLICAR), "botão de publicar na última tela (não foi clicado)")
    print("\n[opções de cada lista]")
    for nome, opcoes in listas.items():
        print(f"  {nome} ({len(opcoes)}): " + " | ".join(opcoes))


def comprar(pagina):
    print("\n[comprar no Marketplace]")
    pagina.goto(config.URL_BUSCA, wait_until="domcontentloaded")
    pagina.wait_for_timeout(4000)
    checar(visivel(pagina, [config.SEL_CAMPO_BUSCA]), "campo de busca")
    pagina.fill(config.SEL_CAMPO_BUSCA, "onix")
    pagina.press(config.SEL_CAMPO_BUSCA, "Enter")
    pagina.wait_for_timeout(5000)
    for nome, sel in (("preço mínimo", config.SEL_CAMPO_PRECO_MIN), ("preço máximo", config.SEL_CAMPO_PRECO_MAX),
                      ("anúncios na lista", config.SEL_CARD_POST), ("localização", config.SEL_LINK_LOCALIZACAO)):
        checar(visivel(pagina, [sel]), nome)
    link = pagina.locator(config.SEL_CARD_POST).first.get_attribute("href").split("?")[0]
    pagina.click(config.SEL_LINK_LOCALIZACAO)
    pagina.wait_for_timeout(2000)
    for nome, sel in (("cidade", config.SEL_CAMPO_CIDADE), ("raio", config.SEL_SELECT_RAIO), ("aplicar", config.SEL_BTN_APLICAR_LOC)):
        checar(visivel(pagina, [sel]), nome)

    # daqui em diante nada que grave sai deste computador: nem mensagem, nem "visto"
    def so_leitura(rota):
        nome = re.search(r"fb_api_req_friendly_name=([^&]+)", rota.request.post_data or "")
        rota.continue_() if nome and "Mutation" not in nome.group(1) else rota.abort()
    pagina.route("**/api/graphql/**", so_leitura)
    pagina.route_web_socket(re.compile(".*"), lambda ws: None)
    pagina.goto("https://www.facebook.com" + link, wait_until="domcontentloaded")
    pagina.wait_for_timeout(4000)
    checar(pagina.locator("h1").count(), "título do anúncio")
    try:
        mensagem.enviar_mensagem(pagina, "ensaio", dry_run=True)
        caixa = pagina.locator('[role="dialog"]')
        checar(caixa.locator("textarea").first.input_value() == "ensaio", "mensagem escrita na caixa (não foi enviada)")
        checar(caixa.locator(config.SEL_BTN_ENVIAR_MSG).count() == 1, "botão de enviar dentro da caixa (não foi clicado)")
    except Exception as exc:
        checar(False, f"abrir a conversa: {str(exc).splitlines()[0]}")


def pela_pagina(pagina):
    print("[post pela Página]")
    site = fbp.SiteFacebookPagina()
    try:
        site.abrir_novo_anuncio(pagina)
        site.preencher(pagina, VEICULO)
        pagina.locator('[role="dialog"] [aria-label="Avançar"]').first.click()
        pagina.wait_for_timeout(3500)
        checar(visivel(pagina, ['[role="dialog"] [aria-label="Postar"]']), "botão Postar (não foi clicado)")
    finally:
        pagina.goto("https://www.facebook.com/", wait_until="domcontentloaded")   # larga o post sem publicar
        pagina.wait_for_timeout(4000)
        checar(fbp.voltar_ao_perfil_pessoal(pagina), "voltou ao perfil pessoal")


if __name__ == "__main__":
    fb.enviar_fotos = fbp.enviar_fotos = _enviar_foto
    fb.dump_diagnostico = fbp.dump_diagnostico = lambda *a: None
    with sync_playwright() as pw:
        contexto, aba = abrir_navegador(pw)
        aba.set_default_timeout(10000)
        try:
            for parte in ([pela_pagina] if "pagina" in sys.argv[1:] else [anunciar, comprar]):
                try:
                    parte(aba)
                except Exception as erro:
                    checar(False, f"{parte.__name__} parou: {str(erro).splitlines()[0][:160]}")
        finally:
            contexto.close()
    print("\nRESULTADO:", f"{len(mudou)} item(ns) para ajustar" if mudou else "tudo como o bot espera")
    sys.exit(bool(mudou))
