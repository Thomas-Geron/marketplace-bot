# src/venda/sites/site_facebook.py
"""
Facebook Marketplace — anúncio de veículo (/marketplace/create/vehicle).

Usa o MESMO perfil do Chrome do bot de compra. Seletores calibrados com
capturas reais da interface pt-BR (jul/2026):
- os campos não têm mais aria-label: os comboboxes (Tipo de veículo, Ano)
  são <label role="combobox"> nomeados via aria-labelledby, e os campos de
  texto (Fabricante, Modelo, Preço, Descrição) têm o rótulo num <span>
  dentro do <label> — daí os seletores role=...[name=...] e :has-text.
- Fabricante deixou de ser combobox: hoje é campo de texto.
- Quilometragem, Cor, Combustível e Câmbio só entram no DOM depois que o
  Tipo de veículo é selecionado.
"""
import re
import time
import unicodedata

from venda.sites.base import (
    SiteAdapter, preencher_campo, clicar, enviar_fotos, dump_diagnostico)


def _chave(texto):
    """minúsculas e sem acentos, para casar valores do banco com opções do FB."""
    texto = unicodedata.normalize("NFD", str(texto or ""))
    return "".join(c for c in texto if unicodedata.category(c) != "Mn").strip().lower()


# cor do banco (normalizada por _chave) → rótulos candidatos da "Cor externa" no
# FB. O nome atual vem primeiro (dez/2026: "Prata" virou "Prateado"); o antigo
# fica de reserva porque o Facebook muda a tela conta por conta.
CORES_FB = {
    "preto": ["Preto"], "branco": ["Branco"], "prata": ["Prateado", "Prata"],
    "cinza": ["Cinza"], "grafite": ["Cinza"], "vermelho": ["Vermelho"],
    "vinho": ["Bordô", "Vermelho"], "bordo": ["Bordô", "Vermelho"],
    "azul": ["Azul"], "verde": ["Verde"], "amarelo": ["Amarelo"],
    "laranja": ["Laranja"], "marrom": ["Marrom"], "dourado": ["Dourado"],
    "bege": ["Bege"], "bronze": ["Bronze"], "rosa": ["Rosa"], "roxo": ["Roxo"],
    "turquesa": ["Turquesa"],
}

# botão que publica: "Postar" desde dez/2026, antes "Publicar". Só nome EXATO:
# por pedaço de texto casaria com "Promover classificado após publicar", que é pago.
SEL_PUBLICAR = [f'role=button[name="{nome}"]' for nome in (
    "Postar", "Postar agora", "Publicar", "Publicar agora")]

# combustível do banco (normalizado) → rótulos candidatos da opção no FB
COMBUSTIVEL_FB = {
    "flex": ["Flex"],
    "gasolina": ["Gasolina"],
    "diesel": ["Diesel"],
    "eletrico": ["Elétrico"],
    "hibrido": ["Híbrido"],
    "alcool": ["Outra", "Outro"],
    "etanol": ["Outra", "Outro"],
    "gnv": ["Outra", "Outro"],
}


# "Estilo da carroceria" é OBRIGATÓRIO no Facebook (sem ele o botão de
# publicar não libera). O valor vem do campo `carroceria` do banco; o nome
# usado lá nem sempre é o do Facebook ("Perua" → "Station wagon"), daí a
# tradução abaixo (chaves já normalizadas por _chave: sem acento, minúsculas).
CARROCERIA_FB = {
    "hatch": "Hatch", "hatchback": "Hatch",
    "sedan": "Sedã", "seda": "Sedã",
    "suv": "SUV", "utilitario esportivo": "SUV", "crossover": "SUV",
    "picape": "Picape", "pickup": "Picape", "pick-up": "Picape",
    "caminhonete": "Picape",
    "perua": "Station wagon", "station wagon": "Station wagon",
    "wagon": "Station wagon", "sw": "Station wagon",
    "minivan": "Minivan", "van": "Minivan", "monovolume": "Minivan",
    "cupe": "Cupê", "coupe": "Cupê",
    "conversivel": "Conversível", "cabriolet": "Conversível",
    "cabrio": "Conversível", "roadster": "Conversível",
    "compacto": "Carro compacto", "carro compacto": "Carro compacto",
}

# reserva: quando o banco não traz a carroceria, ela quase sempre está escrita
# no modelo/versão ("ONIX HATCH LTZ"). Casamento por palavra inteira: sigla
# solta dentro de outra palavra já trocou o fabricante por GMC uma vez.
_CARROCERIA = (
    (r"\b(hatchback|hatch|hb)\b", "Hatch"),
    (r"\b(sedan|seda)\b", "Sedã"),
    (r"\b(suv)\b", "SUV"),
    (r"\b(picape|pickup|pick-up)\b", "Picape"),
    (r"\b(station|sw|perua|variant|avant|touring|estate)\b", "Station wagon"),
    (r"\b(minivan|monovolume|van)\b", "Minivan"),
    (r"\b(cupe|coupe)\b", "Cupê"),
    (r"\b(conversivel|cabrio|cabriolet|roadster|spider|spyder)\b",
     "Conversível"),
    (r"\b(compacto)\b", "Carro compacto"),
)


def _carroceria_do_texto(veiculo):
    """Carroceria escrita no modelo/versão, ou None."""
    texto = _chave(" ".join(
        str(v) for v in (veiculo.get("modelo"), veiculo.get("versao"),
                         veiculo.get("titulo")) if v))
    for padrao, rotulo in _CARROCERIA:
        if re.search(padrao, texto):
            return rotulo
    return None


def opcoes_carroceria(veiculo):
    """Candidatos para "Estilo da carroceria", do mais confiável ao menos:
    o campo `carroceria` do banco (traduzido para o rótulo do Facebook e
    também cru, caso o site use o mesmo nome), depois o que estiver escrito
    no modelo/versão e, por último, "Outro" — o campo é obrigatório, então
    ficar sem resposta significaria não conseguir publicar.

    Devolve (candidatos, origem) para o log dizer de onde veio o valor.
    """
    candidatos = []
    bruto = str(veiculo.get("carroceria") or "").strip()
    if bruto:
        traduzido = CARROCERIA_FB.get(_chave(bruto))
        if traduzido:
            candidatos.append(traduzido)
        candidatos.append(bruto)
        origem = "banco"
    else:
        origem = None

    do_texto = _carroceria_do_texto(veiculo)
    if do_texto:
        candidatos.append(do_texto)
        origem = origem or "modelo/versão"

    candidatos.append("Outro")
    return list(dict.fromkeys(candidatos)), origem or "padrão"


def _opcoes_marca(marca):
    """Rótulos candidatos para o Fabricante, do mais específico ao menos.

    O banco guarda a marca no padrão FIPE ("GM - Chevrolet", "VW - VolksWagen")
    e o Facebook usa só o nome comercial ("Chevrolet", "Volkswagen"): o nome
    depois do hífen vem PRIMEIRO. A sigla sozinha nunca entra — "GM" casaria
    com "GMC".
    """
    texto = str(marca or "").strip()
    if not texto:
        return []
    candidatos = []
    if " - " in texto:
        candidatos.append(texto.split(" - ", 1)[1].strip())
    candidatos.append(texto)
    return list(dict.fromkeys(c for c in candidatos if c))


def _opcoes_cambio(valor):
    """Rótulos candidatos no FB para o câmbio do banco (None se não mapear)."""
    chave = _chave(valor)
    if "manual" in chave:
        return ["Câmbio manual", "Transmissão manual"]
    if "autom" in chave or "cvt" in chave:
        return ["Câmbio automático", "Transmissão automática"]
    return None


# tamanho mínimo para aceitar casamento por prefixo: sem isso "GM" casaria
# com "GMC" e o anúncio sairia com o fabricante errado
_MIN_PREFIXO = 5

_JS_OPCOES = r"""
() => [...document.querySelectorAll('[role="option"],[role="menuitem"]')]
  .map(e => (e.innerText || '').replace(/\s+/g, ' ').trim())
  .filter(Boolean)
"""


def _casar_opcao(opcoes, rotulos_opcao):
    """Escolhe, entre as opções REAIS do dropdown, a que corresponde ao valor
    do banco. Compara sem acento/caixa e só aceita prefixo em textos longos —
    casar por pedaço curto já trocou 'GM - Chevrolet' por 'GMC'."""
    por_chave = {}
    for opcao in opcoes:
        por_chave.setdefault(_chave(opcao), opcao)

    for rotulo in rotulos_opcao:
        chave = _chave(rotulo)
        if chave in por_chave:                       # igual (ignorando acento)
            return por_chave[chave]

    for rotulo in rotulos_opcao:
        chave = _chave(rotulo)
        if len(chave) < _MIN_PREFIXO:
            continue
        for chave_opcao, original in por_chave.items():
            if chave_opcao.startswith(chave):        # "Carro" -> "Carro/picape"
                return original
    return None


def _selecionar_combobox(pagina, rotulos_campo, rotulos_opcao, nome_campo):
    """Abre um combobox do formulário, escolhe a opção equivalente ao valor do
    banco e confirma o que ficou selecionado. Se nada casar, salva um
    diagnóstico com o dropdown ABERTO e fecha com Escape. Retorna True/False."""
    candidatos_campo = []
    for rotulo in rotulos_campo:
        candidatos_campo.append(f'role=combobox[name="{rotulo}"]')
    for rotulo in rotulos_campo:
        candidatos_campo.append(f'label[role="combobox"]:has-text("{rotulo}")')
    for rotulo in rotulos_campo:
        candidatos_campo.append(f'label[role="combobox"][aria-label="{rotulo}"]')
    if not clicar(pagina, candidatos_campo, f"abrir '{nome_campo}'"):
        return False
    pagina.wait_for_timeout(800)

    try:
        opcoes = pagina.evaluate(_JS_OPCOES)
    except Exception:
        opcoes = []
    escolhida = _casar_opcao(opcoes, rotulos_opcao)

    if escolhida:
        # o log mostra o que foi REALMENTE escolhido, não o que se pretendia
        if clicar(pagina, [
            f'[role="option"]:text-is("{escolhida}")',
            f'[role="menuitem"]:text-is("{escolhida}")',
            f'[role="option"]:has-text("{escolhida}")',
        ], f"{nome_campo}: '{escolhida}'"):
            if _chave(escolhida) != _chave(rotulos_opcao[0]):
                print(f"    (banco dizia '{rotulos_opcao[0]}' — o Facebook "
                      f"chama de '{escolhida}')")
            pagina.wait_for_timeout(600)
            return True
    else:
        print(f"  ! {nome_campo}: '{rotulos_opcao[0]}' não existe na lista do "
              f"Facebook ({len(opcoes)} opções) — deixando em branco para você "
              "escolher")

    # captura com o dropdown aberto: o diagnóstico lista as opções reais
    momento = "opcoes-" + _chave(nome_campo).replace(" ", "-")
    dump_diagnostico(pagina, "facebook", momento)
    pagina.keyboard.press("Escape")  # não deixar o dropdown aberto travando o resto
    pagina.wait_for_timeout(300)
    return False


def _tokens(veiculo):
    """Pedaços do anúncio que servem para reconhecê-lo na lista de vendas."""
    partes = [veiculo.get("modelo"), veiculo.get("ano")]
    return [_chave(str(p)) for p in partes if p]


JS_MEUS_ANUNCIOS = """
  () => {
    const vistos = {};
    for (const a of document.querySelectorAll('a[href*="/marketplace/item/"]')) {
      const m = (a.getAttribute('href') || '').match(/\\/marketplace\\/item\\/(\\d+)/);
      if (!m) continue;
      let caixa = a;
      for (let i = 0; i < 4 && caixa.parentElement; i++) caixa = caixa.parentElement;
      if (!vistos[m[1]]) vistos[m[1]] = (caixa.innerText || '').trim().slice(0, 300);
    }
    return vistos;
  }
"""


class SiteFacebook(SiteAdapter):
    id = "facebook"
    nome = "Facebook Marketplace"
    suporta_exclusao = True
    url_home = "https://www.facebook.com/marketplace/"

    def abrir_novo_anuncio(self, pagina):
        pagina.goto("https://www.facebook.com/marketplace/create/vehicle")
        pagina.wait_for_load_state("domcontentloaded")
        # o formulário é montado por JS bem depois do domcontentloaded —
        # espera o primeiro combobox aparecer em vez de um tempo fixo
        try:
            pagina.wait_for_selector('[role="combobox"]', timeout=30000)
        except Exception:
            print(f"  ! formulário não apareceu em 30s (url atual: {pagina.url})")
        pagina.wait_for_timeout(2000)

    def preencher(self, pagina, veiculo):
        dump_diagnostico(pagina, self.id, "inicio")
        # o que não couber em campo estruturado é somado à descrição no final
        descricao_extra = []

        # tipo de veículo — primeiro passo: destrava os demais campos
        # (Quilometragem, Cor, Combustível e Câmbio só entram no DOM depois)
        _selecionar_combobox(
            pagina, ["Tipo de veículo"], ["Carro/caminhão", "Carro"],
            "Tipo de veículo")
        pagina.wait_for_timeout(1500)

        enviar_fotos(pagina, veiculo, [
            'input[type="file"][accept*="image"]',
            'input[type="file"]',
        ])
        pagina.wait_for_timeout(1500)

        if veiculo.get("ano"):
            _selecionar_combobox(pagina, ["Ano"], [str(veiculo["ano"])], "Ano")

        # fabricante: combobox depois que o Tipo de veículo é escolhido;
        # na variante antiga do formulário era campo de texto — tenta os dois
        marca = str(veiculo.get("marca") or "").strip()
        if marca:
            opcoes_marca = _opcoes_marca(marca)
            if not _selecionar_combobox(
                    pagina, ["Fabricante"], opcoes_marca, "Fabricante"):
                preencher_campo(pagina, [
                    'label:has-text("Fabricante") input',
                    'input[aria-label="Fabricante"]',
                    'role=textbox[name="Fabricante"]',
                ], marca, "Fabricante (texto)")

        # modelo + versão juntos: o FB monta o título como "Ano Fabricante Modelo"
        modelo = " ".join(
            str(p) for p in (veiculo.get("modelo"), veiculo.get("versao")) if p)
        preencher_campo(pagina, [
            'label:has-text("Modelo") input',
            'input[aria-label="Modelo"]',
            'role=textbox[name="Modelo"]',
        ], modelo, "Modelo")

        preencher_campo(pagina, [
            'label:has-text("Quilometragem") input',
            'input[aria-label="Quilometragem"]',
            'role=textbox[name="Quilometragem"]',
        ], veiculo.get("km"), "Quilometragem")

        preencher_campo(pagina, [
            'label:has-text("Preço") input',
            'input[aria-label="Preço"]',
            'role=textbox[name="Preço"]',
        ], veiculo.get("preco"), "Preço")

        # obrigatório: sem ele o Facebook não libera o botão de publicar
        carrocerias, origem = opcoes_carroceria(veiculo)
        if origem == "padrão":
            print("  ! carroceria ausente no banco e no modelo/versão — "
                  "usando 'Outro' (troque na janela se quiser)")
        else:
            print(f"  Estilo da carroceria: '{carrocerias[0]}' (do {origem})")
        if not _selecionar_combobox(pagina, ["Estilo da carroceria"],
                                    carrocerias, "Estilo da carroceria"):
            print("  ! sem o Estilo da carroceria o Facebook NÃO libera o "
                  "botão de publicar — escolha na janela")

        cor = veiculo.get("cor")
        if cor:
            rotulos = CORES_FB.get(_chave(cor))
            if not (rotulos and _selecionar_combobox(
                    pagina, ["Cor externa", "Cor exterior"], rotulos,
                    "Cor externa")):
                descricao_extra.append(f"Cor {cor}")

        combustivel = veiculo.get("combustivel")
        if combustivel:
            rotulos = COMBUSTIVEL_FB.get(_chave(combustivel))
            ok = bool(rotulos) and _selecionar_combobox(
                pagina, ["Combustível", "Tipo de combustível"], rotulos,
                "Combustível")
            # 'Outra' no FB não diz qual é o combustível — registra na descrição
            if not ok or rotulos == ["Outra", "Outro"]:
                descricao_extra.append(f"Combustível {combustivel}")

        cambio = veiculo.get("cambio")
        if cambio:
            rotulos = _opcoes_cambio(cambio)
            if not (rotulos and _selecionar_combobox(
                    pagina, ["Câmbio", "Transmissão"], rotulos, "Câmbio")):
                descricao_extra.append(f"Câmbio {cambio}")

        # descrição: apenas o que não tem campo estruturado no formulário
        partes = []
        if veiculo.get("portas"):
            partes.append(f"{veiculo['portas']} portas")
        if veiculo.get("opcionais"):
            partes.append(f"Opcionais: {veiculo['opcionais']}")
        partes.extend(descricao_extra)
        descricao = "\n".join(partes) or (veiculo.get("descricao") or "")
        preencher_campo(pagina, [
            'label:has-text("Descrição") textarea',
            'textarea[aria-label="Descrição"]',
            'role=textbox[name="Descrição"]',
            "textarea",
        ], descricao, "Descrição")

        dump_diagnostico(pagina, self.id, "fim")
        time.sleep(2)  # tempo para revisar visualmente

    def publicar(self, pagina):
        # o formulário pode ter etapa intermediária "Avançar" antes do botão final
        if clicar(pagina, [
            'div[aria-label="Avançar"][role="button"]',
            'div[role="button"]:has-text("Avançar")',
        ], "Avançar"):
            pagina.wait_for_timeout(1500)
        clicar(pagina, SEL_PUBLICAR, "Postar", obrigatorio=True)
        pagina.wait_for_timeout(4000)

    def excluir_anuncio(self, pagina, veiculo):
        """Tira o classificado do ar pelo painel 'Seus classificados'.

        Só devolve True depois de CONFERIR que o anúncio sumiu da lista —
        seletor errado vira 'não excluído' (e uma captura em debug/), nunca
        um sucesso falso que apagaria o registro local à toa.
        """
        alvo = self._achar_anuncio(pagina, veiculo)
        if alvo is None:
            print("  ! não achei este veículo em 'Seus classificados'")
            dump_diagnostico(pagina, self.id, "excluir-sem-anuncio")
            return False
        item_id, _ = alvo

        cartao = pagina.locator(
            f'a[href*="/marketplace/item/{item_id}"]').first.locator(
            "xpath=ancestor::div[4]")
        menu = cartao.locator(
            '[aria-haspopup="menu"], [aria-label="Mais opções"], '
            '[aria-label="Mais"]').first
        if menu.count() == 0:
            print("  ! não achei o menu (…) do anúncio")
            dump_diagnostico(pagina, self.id, "excluir-sem-menu")
            return False
        menu.click()
        pagina.wait_for_timeout(2500)

        if not clicar(pagina, [
            '[role="menuitem"]:has-text("Excluir")',
            '[role="menu"] [role="button"]:has-text("Excluir")',
        ], "Excluir classificado"):
            dump_diagnostico(pagina, self.id, "excluir-sem-item-menu")
            return False
        pagina.wait_for_timeout(2500)

        # o Facebook pede confirmação (às vezes com um motivo antes)
        clicar(pagina, [
            '[role="dialog"] [aria-label="Excluir"]',
            '[role="dialog"] [role="button"]:has-text("Excluir")',
            '[role="dialog"] [role="button"]:has-text("Confirmar")',
        ], "confirmar exclusão")
        pagina.wait_for_timeout(5000)

        # confere: o anúncio precisa ter sumido da lista
        if self._achar_anuncio(pagina, veiculo) is None:
            return True
        print("  ! o anúncio continua na lista depois da exclusão")
        dump_diagnostico(pagina, self.id, "excluir-nao-confirmado")
        return False

    def _achar_anuncio(self, pagina, veiculo):
        """(id, texto) do classificado deste veículo, ou None."""
        pagina.goto("https://www.facebook.com/marketplace/you/selling")
        pagina.wait_for_load_state("domcontentloaded")
        pagina.wait_for_timeout(6000)
        tokens = _tokens(veiculo)
        if not tokens:
            return None
        for item_id, texto in (pagina.evaluate(JS_MEUS_ANUNCIOS) or {}).items():
            chave = _chave(texto)
            if all(t in chave for t in tokens):
                return item_id, texto
        return None
