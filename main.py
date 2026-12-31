import streamlit as st
import streamlit.components.v1 as components
import requests
import json
import unicodedata
import re
import time
import math
import uuid
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor, as_completed, wait

# --- CONFIGURAÇÕES E CONSTANTES ---
ORG_ID = "161"
DOMINIO_SHIBATA = "loja.shibata.com.br"
API_SHIBATA = f"https://services.vipcommerce.com.br/api-admin/v1/org/{ORG_ID}"
# Credenciais públicas de visitante (as mesmas que o site da loja envia para qualquer pessoa)
USUARIO_LOJA_SHIBATA = "loja"
CHAVE_LOJA_SHIBATA = "df072f85df9bf7dd71b6811c34bdbaa4f219d98775b56cff9dfa5f8ca1bf8469"

LOGO_SHIBATA_URL = "https://rawcdn.githack.com/gymbr/precosmercados/main/logo-shibata.png"
LOGO_NAGUMO_URL = "https://rawcdn.githack.com/gymbr/precosmercados/main/logo-nagumo2.png"
DEFAULT_IMAGE_URL = "https://rawcdn.githack.com/gymbr/precosmercados/main/sem-imagem.png"
ID_LOJA = "22"
# Atacadão
REGION_ID_BASE64 = "U1cjYXRhY2FkYW9icjY1Ng=="
SELLER_ID = "atacadaobr656"
LOGO_ATACADAO_URL = "https://rawcdn.githack.com/gymbr/precosmercados/main/logo-atacadao.png"
ITENS_POR_PAGINA = 24
ALTURA_LOGO = "27px"  # altura do logo do Shibata, usada nos logos do Nagumo e Atacadão
FOOTER_HEIGHT = "56px"  # ← Ajuste aqui a altura do rodapé

# Sessão global do requests para manter e validar os cookies do servidor
NAGUMO_SESSION = requests.Session()

# --- FUNÇÕES UTILITÁRIAS COMUNS ---
def remover_acentos(texto):
    if not texto: return ""
    return ''.join(c for c in unicodedata.normalize('NFD', texto) if unicodedata.category(c) != 'Mn').lower()

def gerar_formas_variantes(termo):
    variantes = {termo}
    if termo.endswith("s"): variantes.add(termo[:-1])
    else: variantes.add(termo + "s")
    return list(variantes)

def formatar_reais(valor, casas=2):
    return f"R$ {valor:.{casas}f}".replace('.', ',')

def slugify(text):
    text = remover_acentos(text)
    text = re.sub(r'[^a-z0-9\s-]', '', text).strip()
    text = re.sub(r'[-\s]+', '-', text)
    return text

# --- LÓGICA DE CÁLCULO SHIBATA ---
def calcular_precos_papel(descricao, preco_total):
    desc_minus = descricao.lower()
    match_leve = re.search(r'leve\s*(\d+)', desc_minus)
    q_rolos = int(match_leve.group(1)) if match_leve else (
        int(m.group(1)) if (m := re.search(r'(\d+)\s*(rolos|unidades|uni|pacotes|pacote)', desc_minus)) else None
    )
    match_metros = re.search(r'(\d+(?:[\.,]\d+)?)\s*m(?:etros)?', desc_minus)
    m_rolos = float(match_metros.group(1).replace(',', '.')) if match_metros else None
    if q_rolos and m_rolos:
        preco_por_metro = preco_total / (q_rolos * m_rolos)
        return preco_por_metro, f"R$ {preco_por_metro:.3f}".replace('.', ',') + "/m"
    return None, None

def calcular_preco_unidade(descricao, preco_total):
    desc_minus = remover_acentos(descricao)
    m_kg = re.search(r'(\d+(?:[\.,]\d+)?)\s*(kg|quilo)', desc_minus)
    if m_kg:
        peso = float(m_kg.group(1).replace(',', '.'))
        return preco_total / peso, f"R$ {preco_total / peso:.2f}".replace('.', ',') + "/kg"
    m_g = re.search(r'(\d+(?:[\.,]\d+)?)\s*(g|gramas?)', desc_minus)
    if m_g:
        peso = float(m_g.group(1).replace(',', '.')) / 1000
        return preco_total / peso, f"R$ {preco_total / peso:.2f}".replace('.', ',') + "/kg"
    match_l = re.search(r'(\d+(?:[\.,]\d+)?)\s*(l|litros?)', desc_minus)
    if match_l:
        litros = float(match_l.group(1).replace(',', '.'))
        return preco_total / litros, f"R$ {preco_total / litros:.2f}".replace('.', ',') + "/L"
    match_ml = re.search(r'(\d+(?:[\.,]\d+)?)\s*(ml|mililitros?)', desc_minus)
    if match_ml:
        litros = float(match_ml.group(1).replace(',', '.')) / 1000
        return preco_total / litros, f"R$ {preco_total / litros:.2f}".replace('.', ',') + "/L"
    return None, None

def calcular_preco_papel_toalha(descricao, preco_total):
    desc = descricao.lower()
    qtd_unidades = int(m.group(1)) if (m := re.search(r'(\d+)\s*(rolos|unidades|pacotes|pacote|kits?)', desc)) else None
    folhas_por_unidade = int(m.group(1)) if (m := re.search(r'(\d+)\s*(folhas|toalhas)(?:\s*cada)?', desc)) else None

    match_leve_folhas = re.search(r'leve\s*(\d+)\s*pague\s*\d+\s*folhas', desc)
    if match_leve_folhas:
        folhas_leve = int(match_leve_folhas.group(1))
        return folhas_leve, preco_total / folhas_leve if folhas_leve else None

    match_leve_pague = re.findall(r'(\d+)', desc)
    folhas_leve = max(int(n) for n in match_leve_pague) if 'leve' in desc and 'folhas' in desc and match_leve_pague else None

    m_kit = re.search(r'unidades por kit[:\- ]+(\d+)', desc)
    m_rolo = re.search(r'quantidade de folhas por (?:rolo|unidade)[:\- ]+(\d+)', desc)
    if m_kit and m_rolo:
        total_folhas = int(m_kit.group(1)) * int(m_rolo.group(1))
        return total_folhas, preco_total / total_folhas if total_folhas else None

    if qtd_unidades and folhas_por_unidade:
        total_folhas = qtd_unidades * folhas_por_unidade
        return total_folhas, preco_total / total_folhas if total_folhas else None

    if folhas_por_unidade: return folhas_por_unidade, preco_total / folhas_por_unidade
    if folhas_leve: return folhas_leve, preco_total / folhas_leve
    return None, None

def formatar_preco_shibata(preco_total, qtd, unidade):
    if not unidade: return f"R$ {preco_total:.2f}".replace('.', ',')
    u = unidade.lower()
    if qtd and qtd != 1:
        return f"R$ {preco_total:.2f}".replace('.', ',') + f"/{str(qtd).replace('.', ',')}{u}"
    return f"R$ {preco_total:.2f}".replace('.', ',') + f"/{u}"

# --- LÓGICA NAGUMO TURBO ---
def contem_papel_toalha(texto):
    texto = remover_acentos(texto.lower())
    return "papel" in texto and "toalha" in texto

def extrair_info_papel_toalha(nome, descricao):
    texto_nome = remover_acentos(nome.lower())
    texto_completo = f"{texto_nome} {remover_acentos(descricao.lower())}"

    for texto in [texto_nome, texto_completo]:
        match = re.search(r'(\d+)\s*(un|unidades?|rolos?)\s*.*?(\d+)\s*(folhas|toalhas)', texto)
        if match:
            rolos, folhas_por_rolo = int(match.group(1)), int(match.group(3))
            return rolos, folhas_por_rolo, rolos * folhas_por_rolo, f"{rolos} {match.group(2)}, {folhas_por_rolo} {match.group(4)}"
        match = re.search(r'(\d+)\s*(folhas|toalhas)', texto)
        if match: return None, None, int(match.group(1)), f"{match.group(1)} {match.group(2)}"

    m_un = re.search(r"(\d+)\s*(un|unidades?)", texto_completo)
    if m_un: return None, None, int(m_un.group(1)), f"{m_un.group(1)} unidades"
    return None, None, None, None

def extrair_descricao_remota_nagumo(url_produto):
    """Acessa a URL interna do produto no Nagumo para capturar a especificação detalhada"""
    if not url_produto or url_produto == '#': return ""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    try:
        cookies_fixos = {
            "dw_store": ID_LOJA,
            "hasSelectedStore": ID_LOJA,
            "selectedStore": ID_LOJA,
            "meunagumo_store": ID_LOJA
        }
        response = NAGUMO_SESSION.get(url_produto, headers=headers, cookies=cookies_fixos, timeout=6)
        if response.status_code == 200:
            soup = BeautifulSoup(response.text, "html.parser")
            tag_descricao = soup.find("p", class_="product-detail__longDescription")
            if tag_descricao:
                return tag_descricao.get_text(strip=True)
    except: pass
    return ""

def calcular_preco_unitario_nagumo(preco_valor, nome, descricao, medida_venda, is_weighable=False, link_produto='#'):
    nome_lower = nome.lower()
    nome_norm = remover_acentos(nome_lower)

    if "papel higi" in nome_norm:
        def extrair_rolos_metros(texto):
            r, m = None, None
            m_rolos = re.search(r'\bleve\s*(\d+)', texto)
            if not m_rolos:
                m_rolos = re.search(r'\bl\s*(\d+)\s*p\s*\d+', texto)
            if not m_rolos:
                m_rolos = re.search(r'(\d+)\s*(?:rolos?|unidades?|un)\b', texto)
            if not m_rolos:
                m_rolos = re.search(r'(?:c/|com)\s*(\d+)', texto)
            if m_rolos:
                r = float(m_rolos.group(1))
            m_metros = re.search(r'(\d+[.,]?\d*)\s*(m|metros?|mts?)(?!\w)', texto)
            if m_metros:
                m = float(m_metros.group(1).replace(',', '.'))
            return r, m

        rolos, metros = extrair_rolos_metros(nome_lower)

        if not metros and link_produto != '#':
            descricao_html = extrair_descricao_remota_nagumo(link_produto)
            if descricao_html:
                descricao = (descricao or "") + " " + descricao_html

        if (not rolos or not metros) and descricao:
            desc_lower = descricao.lower()
            r_desc, m_desc = extrair_rolos_metros(desc_lower)
            if not rolos and r_desc: rolos = r_desc
            if not metros and m_desc: metros = m_desc

        if rolos and metros and rolos > 0 and metros > 0:
            return f"R$ {preco_valor / (rolos * metros):.3f}/m".replace('.', ',')

    if is_weighable:
        return f"R$ {preco_valor:.2f}/kg".replace('.', ',')

    match = re.search(r'(\d+[.,]?\d*)\s*(kg|g|l|ml)', nome_lower)
    if match:
        try:
            valor = float(match.group(1).replace(',', '.'))
            unid = match.group(2)
            if valor > 0:
                if unid == 'g': return f"R$ {preco_valor / (valor/1000):.2f}/kg".replace('.', ',')
                if unid == 'kg': return f"R$ {preco_valor / valor:.2f}/kg".replace('.', ',')
                if unid == 'ml': return f"R$ {preco_valor / (valor/1000):.2f}/L".replace('.', ',')
                if unid == 'l': return f"R$ {preco_valor / valor:.2f}/L".replace('.', ',')
        except: pass

    match_un = re.search(r'(\d+)\s*(un|unidades?|rolos?)', nome_lower)
    if match_un:
        try:
            qtd = float(match_un.group(1))
            if qtd > 0: return f"R$ {preco_valor / qtd:.2f}/un".replace('.', ',')
        except: pass

    if medida_venda == "unity":
        return f"R$ {preco_valor:.2f}/un".replace('.', ',')

    return "---"

def extrair_valor_unitario(label):
    match = re.search(r"R\$ (\d+[.,]?\d*)", label)
    return float(match.group(1).replace(',', '.')) if match else float('inf')

def inicializar_sessao_nagumo():
    """Garante que a sessão inicial no HTML público exista antes das requisições AJAX paralelas"""
    url_inicializacao = f"https://www.nagumo.com.br/busca?q=Cenoura&idLoja={ID_LOJA}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    cookies_fixos = {
        "dw_store": ID_LOJA,
        "hasSelectedStore": ID_LOJA,
        "selectedStore": ID_LOJA,
        "meunagumo_store": ID_LOJA
    }
    try:
        NAGUMO_SESSION.get(url_inicializacao, headers=headers, cookies=cookies_fixos, timeout=8)
    except: pass

def fetch_api_nagumo(url):
    cookies_fixos = {
        "dw_store": ID_LOJA,
        "hasSelectedStore": ID_LOJA,
        "selectedStore": ID_LOJA,
        "meunagumo_store": ID_LOJA
    }
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": "https://www.nagumo.com.br/"
    }
    try:
        r = NAGUMO_SESSION.get(url, headers=headers, cookies=cookies_fixos, timeout=10)
        if r.status_code == 200:
            return r.json()
    except: pass
    return {}

def preco_sem_cartao(flag):
    """Preço da etiqueta que vale sem o Cartão Nagumo (0 se não houver)"""
    # Na etiqueta do cartão, valueFlag é o preço no cartão e regularValue é o do Meu Nagumo
    campo = 'regularValue' if flag.get('flagType') == 'cartao-nagumo' else 'valueFlag'
    try:
        return float(flag.get(campo) or 0)
    except (TypeError, ValueError):
        return 0.0

def buscar_nagumo_turbo_total(termo_usuario):
    palavras_chave = remover_acentos(termo_usuario).split()
    if not palavras_chave: return []

    termo_api = palavras_chave[0]

    inicializar_sessao_nagumo()

    url_inicial = f"https://www.nagumo.com.br/on/demandware.store/Sites-Nagumo-Site/pt_BR/Search-UpdateGrid?q={termo_api}&start=00&sz={ITENS_POR_PAGINA}&idLoja={ID_LOJA}"
    data_inicial = fetch_api_nagumo(url_inicial)

    total_count = data_inicial.get('productSearch', {}).get('count', 0)
    if total_count == 0: return []

    num_paginas = math.ceil(total_count / ITENS_POR_PAGINA)
    urls = [
        f"https://www.nagumo.com.br/on/demandware.store/Sites-Nagumo-Site/pt_BR/Search-UpdateGrid?q={termo_api}&start={i*ITENS_POR_PAGINA:02d}&sz={ITENS_POR_PAGINA}&idLoja={ID_LOJA}"
        for i in range(num_paginas)
    ]

    all_raw_products = []
    with ThreadPoolExecutor(max_workers=10) as executor:
        resultados = list(executor.map(fetch_api_nagumo, urls))
        for res in resultados:
            all_raw_products.extend(res.get('productsSearchResult', []))

    vistos = set()
    pre_final_list = []

    for p in all_raw_products:
        pid = p.get('id')
        if not pid or pid in vistos or not p.get('available'): continue

        nome = p.get('productName', '')
        nome_norm = remover_acentos(nome)

        if all(k in nome_norm for k in palavras_chave):
            vistos.add(pid)

            sales = p.get('price', {}).get('sales', {})
            preco_final = float(sales.get('value', 0)) if sales.get('value') else 0.0

            list_price = p.get('price', {}).get('list')
            preco_normal = float(list_price.get('value', 0)) if (list_price and list_price.get('value')) else preco_final

            preco_base = preco_final
            for flag in p.get('flagtypes') or []:
                valor = preco_sem_cartao(flag)
                if 0 < valor < preco_final:
                    preco_normal = preco_base
                    preco_final = valor

            has_promo = (preco_final < preco_normal and preco_normal > 0)
            is_weighable = p.get('weighable', False)

            descricao_item = p.get('shortDescription', '') or p.get('longDescription', '') or p.get('description', '')
            if not descricao_item:
                descricao_item = " ".join([str(v) for k, v in p.items() if isinstance(v, str) and 'desc' in k.lower()])

            img_data = p.get('images', {}).get('large', [{}])
            link_item = p.get('productShowFullUrl', '#')

            pre_final_list.append({
                'productName': nome,
                'preco_final': preco_final,
                'preco_normal': preco_normal,
                'has_promo': has_promo,
                'is_weighable': is_weighable,
                'descricao_item': descricao_item,
                'productMeasureValue': p.get('productMeasureValue'),
                'img_url': img_data[0].get('alt', DEFAULT_IMAGE_URL) if img_data else DEFAULT_IMAGE_URL,
                'link': link_item
            })

    final_list = []
    with ThreadPoolExecutor(max_workers=10) as label_executor:
        futures = {
            label_executor.submit(
                calcular_preco_unitario_nagumo,
                item['preco_final'], item['productName'], item['descricao_item'],
                item['productMeasureValue'], item['is_weighable'], item['link']
            ): item for item in pre_final_list
        }
        for future in as_completed(futures):
            item = futures[future]
            label = future.result()
            final_list.append({
                'productName': item['productName'],
                'preco_final': item['preco_final'],
                'preco_normal': item['preco_normal'],
                'has_promo': item['has_promo'],
                'calc_label': label,
                'sort_val': extrair_valor_unitario(label),
                'img_url': item['img_url'],
                'link': item['link']
            })

    return sorted(final_list, key=lambda x: x['sort_val'])

# --- LÓGICA SHIBATA (AUTENTICAÇÃO E BUSCA) ---
@st.cache_data(ttl=1800, show_spinner=False)
def obter_headers_shibata():
    """Gera um token e uma sessão de visitante, como o site da loja faz ao abrir"""
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "DomainKey": DOMINIO_SHIBATA,
        "OrganizationID": ORG_ID,
        "Origin": f"https://www.{DOMINIO_SHIBATA}",
        "Referer": f"https://www.{DOMINIO_SHIBATA}/",
        "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
        "User-Agent": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/154.0.0.0 Mobile Safari/537.36",
        "sessao-id": uuid.uuid4().hex
    }
    r = requests.post(
        f"{API_SHIBATA}/auth/loja/login",
        headers=headers,
        json={"domain": DOMINIO_SHIBATA, "username": USUARIO_LOJA_SHIBATA, "key": CHAVE_LOJA_SHIBATA},
        timeout=10
    )
    if r.status_code != 200:
        # mostra quem recusou e o que respondeu, para diagnóstico
        corpo = " ".join(re.sub(r'<[^>]+>', ' ', r.text).split())[:200]
        raise ValueError(f"HTTP {r.status_code}, servidor {r.headers.get('server', '?')}: {corpo or 'sem resposta'}")
    token = r.json().get('data')
    if not token or not isinstance(token, str):
        raise ValueError("login não retornou token")
    headers["Authorization"] = f"Bearer {token}"

    try:
        r = requests.get(f"{API_SHIBATA}/loja/sessao_cliente", headers=headers, timeout=10)
        r.raise_for_status()
        headers["sessao-id"] = r.json()['data']['sessao_id']
    except Exception:
        pass  # mantém o sessao-id gerado acima

    return headers

def buscar_pagina_shibata(termo, pagina, headers):
    """Retorna (produtos, erro)"""
    termo_url = re.sub(r'[\\/\s%?=]', '+', termo.strip())  # mesmo formato usado pelo site
    url = f"{API_SHIBATA}/filial/1/centro_distribuicao/1/loja/buscas/produtos/termo/{termo_url}?page={pagina}"
    try:
        r = requests.get(url, headers=headers, timeout=10)
        if r.status_code == 200: return r.json().get('data', {}).get('produtos', []), None
        return [], r.status_code
    except Exception as e:
        return [], type(e).__name__

def buscar_shibata(termos_busca):
    """Busca todas as páginas; se o token for recusado, gera outro e tenta mais uma vez"""
    produtos, erros = [], []
    for tentativa in range(2):
        try:
            headers = obter_headers_shibata()
        except Exception as e:
            return [], f"falha no login ({e})"

        produtos, erros = [], []
        with ThreadPoolExecutor(max_workers=8) as exe:
            fs = [exe.submit(buscar_pagina_shibata, t, p, headers) for t in termos_busca for p in range(1, 6)]
            for f in as_completed(fs):
                itens, erro = f.result()
                produtos.extend(itens)
                if erro: erros.append(erro)

        if tentativa == 0 and (401 in erros or 403 in erros):
            obter_headers_shibata.clear()
            continue
        break

    if not produtos and erros:
        return [], f"erro na busca ({erros[0]})"
    return produtos, None

# --- LÓGICA ATACADÃO ---
def calcular_valor_unitario(nome, preco):
    """Retorna o valor numérico do preço por medida para ordenação e a string formatada."""
    padrao = r"(\d+(?:[.,]\d+)?)\s*(kg|g|l|ml|un|uni|unid)"
    match = re.search(padrao, nome, re.IGNORECASE)

    if match and preco > 0:
        qtd = float(match.group(1).replace(',', '.'))
        unidade = match.group(2).lower()

        if qtd <= 0:
            return float('inf'), ""
        if unidade == 'g':
            valor = (preco / qtd) * 1000
            return valor, f"R$ {valor:.2f}/kg".replace('.', ',')
        elif unidade == 'ml':
            valor = (preco / qtd) * 1000
            return valor, f"R$ {valor:.2f}/L".replace('.', ',')
        elif unidade in ['kg', 'l', 'un', 'uni', 'unid']:
            valor = preco / qtd
            suffix = 'un' if 'un' in unidade else unidade
            return valor, f"R$ {valor:.2f}/{suffix}".replace('.', ',')

    return float('inf'), ""

def atacadao_unidade_do_preco(nome):
    """Para itens vendidos por medida ("Banana Prata Quilo"), retorna o sufixo do preço"""
    match = re.search(r'(\d\s*)?\b(quilo|kg|litro|unidade|un)\b\.?\s*$', remover_acentos(nome))
    if not match or match.group(1): return ""  # com número antes é tamanho de embalagem
    return {"quilo": "/kg", "kg": "/kg", "litro": "/L"}.get(match.group(2), "/un")

def atacadao_disponivel(offers):
    """Descarta itens sem oferta, sem preço, sem estoque ou marcados como fora de estoque"""
    if not offers: return False
    oferta = offers[0]
    situacao = str(oferta.get('availability') or '')
    if situacao and not situacao.endswith('InStock'): return False
    if oferta.get('quantity') == 0: return False
    return (oferta.get('price') or 0) > 0

def buscar_atacadao(termo_busca):
    """Retorna (itens, erro). Roda em segundo plano, por isso não chama nada do Streamlit."""
    url = "https://www.atacadao.com.br/api/graphql?operationName=ProductsQuery"
    lista_itens = []
    erro = None
    after = 0
    first = 50

    # Mesma regra do Shibata e Nagumo: ignora acentos e aceita parte da palavra
    palavras_chave = remover_acentos(termo_busca).split()

    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "*/*"
    }

    while True:
        payload = {
            "operationName": "ProductsQuery",
            "variables": {
                "first": first,
                "after": str(after),
                "sort": "score_desc",
                "term": termo_busca,
                "selectedFacets": [
                    {"key": "region-id", "value": REGION_ID_BASE64},
                    {"key": "channel", "value": json.dumps({
                        "salesChannel": "1", "seller": SELLER_ID, "regionId": REGION_ID_BASE64
                    })},
                    {"key": "locale", "value": "pt-BR"}
                ]
            }
        }

        try:
            response = requests.post(url, json=payload, headers=headers, timeout=15)
            if response.status_code != 200:
                erro = f"HTTP {response.status_code}"
                break

            data = response.json()
            products = data.get('data', {}).get('search', {}).get('products', {}).get('edges', [])
            if not products: break

            for edge in products:
                node = edge.get('node', {})
                nome_produto = node.get('name', '')

                nome_norm = remover_acentos(nome_produto)
                if all(k in nome_norm for k in palavras_chave):
                    offers = node.get('offers', {}).get('offers', [])
                    if not atacadao_disponivel(offers):
                        continue
                    price = offers[0]['price']
                    price_atacado = offers[1].get('price') if len(offers) > 1 else None

                    val_num, texto_medida = calcular_valor_unitario(nome_produto, price)
                    sufixo = atacadao_unidade_do_preco(nome_produto)
                    if sufixo:
                        val_num, texto_medida = price, ""  # o próprio preço já é por medida

                    lista_itens.append({
                        "productName": nome_produto,
                        "price": price,
                        "price_atacado": price_atacado,
                        "price_unit_val": val_num,
                        "medida_txt": texto_medida,
                        "sufixo": sufixo,
                        "link": f"https://www.atacadao.com.br/{node.get('slug')}/p",
                        "img": (node.get('image') or [{}])[0].get('url', '')
                    })

            total_count = data.get('data', {}).get('search', {}).get('products', {}).get('pageInfo', {}).get('totalCount', 0)
            after += first
            if after >= total_count: break
        except Exception as e:
            erro = type(e).__name__
            break

    return sorted(lista_itens, key=lambda x: x['price_unit_val']), erro

# --- FUNÇÕES DE RENDERIZAÇÃO ---
def render_shibata_item(p):
    img = f"https://produto-assets-vipcommerce-com-br.br-se1.magaluobjects.com/500x500/{p.get('imagem')}" if p.get('imagem') else DEFAULT_IMAGE_URL

    descricao = p.get('descricao', '')
    descricao_modificada = descricao
    preco_info_extra = ""
    preco_total = p['preco_final']
    preco_formatado = p['preco_str']

    match = re.search(r"/\s*([\d.,]+)\s*(kg|g|l|ml)", preco_formatado.lower())
    if match:
        try:
            q = float(match.group(1).replace(",", "."))
            u = match.group(2).lower()
            if u == "g": q /= 1000; u = "kg"
            elif u == "ml": q /= 1000; u = "l"
            if q > 0: preco_info_extra += f"<div style='color:gray; font-size:0.75em;'>{formatar_reais(preco_total / q, 2)}/{u}</div>"
        except: pass

    if 'papel higienico' in remover_acentos(descricao):
        descricao_modificada = re.sub(r'(folha simples)', r"<span style='color:red;'><b>\1</b></span>", descricao_modificada, flags=re.IGNORECASE)
        descricao_modificada = re.sub(r'(folha dupla|folha tripla)', r"<span style='color:green;'><b>\1</b></span>", descricao_modificada, flags=re.IGNORECASE)

    total_folhas, preco_por_folha = calcular_preco_papel_toalha(descricao, preco_total)
    if total_folhas and preco_por_folha:
        descricao_modificada += f" <span style='color:gray;'>({total_folhas} folhas)</span>"
        preco_info_extra += f"<div style='color:gray; font-size:0.75em;'>{formatar_reais(preco_por_folha, 3)}/folha</div>"
    else:
        _, preco_por_metro_str = calcular_precos_papel(descricao, preco_total)
        if preco_por_metro_str:
            preco_info_extra += f"<div style='color:gray; font-size:0.75em;'>{preco_por_metro_str}</div>"
        elif not re.search(r"/\s*([\d.,]+)\s*(kg|g|l|ml|un|l|ml|folhas?|m)", preco_formatado.lower()):
            _, preco_por_unidade_str = calcular_preco_unidade(descricao, preco_total)
            if preco_por_unidade_str: preco_info_extra += f"<div style='color:gray; font-size:0.75em;'>{preco_por_unidade_str}</div>"

    if not preco_info_extra:
        if re.search(r'1\s*d[uú]zia', descricao.lower()):
            preco_info_extra += f"<div style='color:gray; font-size:0.75em;'>{formatar_reais(preco_total / 12, 4)}/unidade (duzia)</div>"
        else:
            match_contavel = re.search(r'(\d+)\s*(unidades?|ovos?)\b', descricao.lower())
            if match_contavel:
                try:
                    qtd = int(match_contavel.group(1))
                    if qtd > 1:
                        preco_info_extra += f"<div style='color:gray; font-size:0.75em;'>{formatar_reais(preco_total / qtd, 4)}/unidade</div>"
                except: pass

    oferta = p.get('oferta') or {}
    if p.get('em_oferta') and oferta.get('preco_oferta') and oferta.get('preco_antigo'):
        preco_antigo_val = float(oferta.get('preco_antigo'))
        desconto = round(100 * (preco_antigo_val - float(oferta.get('preco_oferta'))) / preco_antigo_val) if preco_antigo_val else 0
        preco_html = f"<div><b>{preco_formatado}</b> <span style='color:red;font-weight: bold;'>({desconto}% OFF)</span></div><div><span style='color:gray; text-decoration: line-through;'>{formatar_reais(preco_antigo_val)}</span></div>"
    else:
        preco_html = f"<div><b>{preco_formatado}</b></div>"

    st.markdown(f"""
        <div class='product-container'>
            <a href='{p['url_final']}' target='_blank' class='product-image' style='text-decoration:none;'>
                <img src='{img}' width='80' style='background-color: white; border-top-left-radius: 6px; border-top-right-radius: 6px; border-bottom-left-radius: 0; border-bottom-right-radius: 0; display: block;'/>
                <img src='{LOGO_SHIBATA_URL}' width='80'
                    style='background-color: white; display: block; margin: 0 auto; border-top: 1.5px solid black; border-top-left-radius: 0; border-top-right-radius: 0; border-bottom-left-radius: 4px; border-bottom-right-radius: 4px; padding: 4.7px 3px; height: {ALTURA_LOGO}; box-sizing: border-box; object-fit: contain;'/>
            </a>
            <div class='product-info'>
                <div style='margin-bottom: 4px;'><a href='{p['url_final']}' target='_blank' style='text-decoration:none; color:inherit;'><b>{descricao_modificada}</b></a></div>
                <div style='font-size:0.85em;'>{preco_html}</div>
                <div style='font-size:0.85em;'>{preco_info_extra}</div>
            </div>
        </div>
        <hr class='product-separator' />
    """, unsafe_allow_html=True)

def render_nagumo_item(p):
    img = p.get('img_url', DEFAULT_IMAGE_URL)
    titulo = p['productName']

    if contem_papel_toalha(titulo):
        _, _, _, texto_exibicao = extrair_info_papel_toalha(titulo, "")
        if texto_exibicao: titulo += f" <span class='info-cinza'>({texto_exibicao})</span>"

    if "papel higi" in remover_acentos(titulo.lower()):
        titulo = re.sub(r"(folha simples)", r"<span style='color:red; font-weight:bold;'>\1</span>", titulo, flags=re.IGNORECASE)
        titulo = re.sub(r"(folha dupla|folha tripla)", r"<span style='color:green; font-weight:bold;'>\1</span>", titulo, flags=re.IGNORECASE)

    preco_normal = p.get('preco_normal', 0.0)
    preco_final = p.get('preco_final', 0.0)

    if p.get('has_promo') and preco_final < preco_normal and preco_normal > 0:
        desconto_percentual = ((preco_normal - preco_final) / preco_normal) * 100
        preco_html = f"<span style='font-weight: bold; font-size: 1rem;'>{formatar_reais(preco_final)}</span> <span style='color: red; font-weight: bold;'>({desconto_percentual:.0f}% OFF)</span><br><span style='text-decoration: line-through; color: gray;'>{formatar_reais(preco_normal)}</span>"
    else:
        preco_html = f"<span style='font-weight: bold; font-size: 1rem;'>{formatar_reais(preco_final)}</span>"

    st.markdown(f"""
        <div style="display: flex; align-items: flex-start; gap: 10px; margin-bottom: 0rem; flex-wrap: wrap;">
            <a href='{p['link']}' target='_blank' style='flex: 0 0 auto; text-decoration:none;'>
                <img src="{img}" width="80" style="background-color: white; border-top-left-radius: 6px; border-top-right-radius: 6px; border-bottom-left-radius: 0; border-bottom-right-radius: 0; display: block;"/>
                <img src="{LOGO_NAGUMO_URL}" width="80" style="height: {ALTURA_LOGO}; box-sizing: border-box; object-fit: contain; background-color: #153561; border-top-left-radius: 0; border-top-right-radius: 0; border-bottom-left-radius: 6px; border-bottom-right-radius: 6px; border: 1.5px solid white; padding: 0px; display: block;"/>
            </a>
            <div style="flex: 1; word-break: break-word; overflow-wrap: anywhere;">
                <div style="margin-bottom: 4px;"><a href='{p['link']}' target='_blank' style='text-decoration:none; color:inherit;'><strong>{titulo}</strong></a></div>
                <div><strong>{preco_html}</strong></div>
                <div style="color: gray;">{p['calc_label']}</div>
            </div>
        </div>
        <hr class='product-separator' />
    """, unsafe_allow_html=True)

def render_lista(produtos):
    if not produtos:
        st.warning("Nenhum produto encontrado.")
        return
    st.markdown(f"<small>✅ {len(produtos)} produto(s) encontrado(s).</small>", unsafe_allow_html=True)
    for p in produtos:
        if p['source'] == 'shibata':
            render_shibata_item(p)
        else:
            render_nagumo_item(p)
    st.markdown(f"""
        <div style="height:{FOOTER_HEIGHT}; display:flex; align-items:center; justify-content:center;
                    border-top:1px solid #333; margin-top:6px; color:gray; font-size:0.7rem;">
            🛒 Preços Mercados &nbsp;·&nbsp; Shibata &amp; Nagumo
        </div>
    """, unsafe_allow_html=True)

def render_atacadao_item(p):
    img = p['img'] or DEFAULT_IMAGE_URL
    medida_html = f"<div style='color:gray;'>{p['medida_txt']}</div>" if p['medida_txt'] else ""

    p_normal = f"R$ {p['price']:.2f}".replace('.', ',') + p['sufixo']
    if p['price_atacado']:
        p_atacado = f"R$ {p['price_atacado']:.2f}".replace('.', ',') + p['sufixo']
        preco_html = f"<div><b>{p_normal}</b> <span class='info-cinza'>(Varejo)</span></div><div><b style='color:green;'>{p_atacado}</b> <span class='info-cinza'>(Atacado)</span></div>"
    else:
        preco_html = f"<div><b>{p_normal}</b></div>"

    # HTML sem linhas em branco nem recuo: uma linha vazia (produto sem preço por medida)
    # fazia o Markdown exibir o restante como bloco de código
    st.markdown(
        f"<div class='product-container'>"
        f"<a href='{p['link']}' target='_blank' class='product-image' style='text-decoration:none;'>"
        f"<img src='{img}' width='80' style='background-color: white; border-top-left-radius: 6px; border-top-right-radius: 6px; display: block;'/>"
        f"<img src='{LOGO_ATACADAO_URL}' width='80' style='height: {ALTURA_LOGO}; box-sizing: border-box; object-fit: contain; background-color: white; display: block; border-top: 1.5px solid black; border-bottom-left-radius: 4px; border-bottom-right-radius: 4px; padding: 3px;'/>"
        f"</a>"
        f"<div class='product-info'>"
        f"<div style='margin-bottom: 4px;'><a href='{p['link']}' target='_blank' style='text-decoration:none; color:inherit;'><b>{p['productName']}</b></a></div>"
        f"<div>{preco_html}</div>"
        f"{medida_html}"
        f"</div></div>"
        f"<hr class='product-separator' />",
        unsafe_allow_html=True
    )

def render_lista_atacadao(produtos):
    if not produtos:
        st.warning("Nenhum produto encontrado.")
        return
    st.markdown(f"<small>✅ {len(produtos)} produto(s) encontrado(s).</small>", unsafe_allow_html=True)
    for p in produtos:
        render_atacadao_item(p)
    st.markdown(f"""
        <div style="height:{FOOTER_HEIGHT}; display:flex; align-items:center; justify-content:center;
                    border-top:1px solid #333; margin-top:6px; color:gray; font-size:0.7rem;">
            🛒 Preços Mercados &nbsp;·&nbsp; Atacadão
        </div>
    """, unsafe_allow_html=True)

def estilo_aba_atacadao(total=None):
    """Complementa o título da 4ª aba via CSS: círculo girando (carregando) ou a quantidade.
    Assim a aba não é recriada e o usuário não é tirado da aba em que está."""
    seletor = '.abas label[for="aba-atacadao"]::after'
    if total is None:
        regra = """content: ""; display: inline-block; flex-shrink: 0;
            width: 10px; height: 10px; margin-left: 6px;
            border: 2px solid rgba(128,128,128,0.35); border-top-color: #FFD600;
            border-radius: 50%; animation: giro-atacadao 0.8s linear infinite;"""
    else:
        regra = f'content: "({total})"; margin-left: 4px; white-space: nowrap;'
    return f"<style>@keyframes giro-atacadao {{ to {{ transform: rotate(360deg); }} }} {seletor} {{ {regra} }}</style>"

def html_abas(totais):
    """Barra das abas; sem totais (primeira busca) mostra só os nomes"""
    t, s, n = [f" ({v})" for v in totais] if totais else ("", "", "")
    opcoes = [("todos", f"Todos{t}"), ("shibata", f"Shibata{s}"), ("nagumo", f"Nagumo{n}"), ("atacadao", "Atacadão")]
    return "<div class='abas'>" + "".join(f"<label for='aba-{i}'>{nome}</label>" for i, nome in opcoes) + "</div>"

def rolar_listas_para_o_topo(etapa):
    """Volta as listas de todas as abas ao topo. O script só roda de novo em uma nova busca."""
    components.html(
        f"""
        <script>
            /* {etapa} {st.session_state.get("buscas_feitas", 0)} */
            function scrollToTop() {{
                const panels = window.parent.document.querySelectorAll('[class*="st-key-painel_"]');
                panels.forEach(function(panel) {{
                    /* aba escondida não aceita rolagem: é exibida só durante o ajuste, sem aparecer na tela */
                    panel.style.setProperty('display', 'flex', 'important');
                    panel.scrollTop = 0;
                    panel.style.removeProperty('display');
                }});
            }}
            scrollToTop();
            setTimeout(scrollToTop, 400);
        </script>
        """,
        height=0,
        width=0,
    )

def processar_mercados(termo):
    """Busca Shibata e Nagumo. Roda em segundo plano, por isso não desenha nada na tela."""
    termos_busca = gerar_formas_variantes(remover_acentos(termo))
    palavras_chave = remover_acentos(termo).split()

    # Nagumo é buscado ao mesmo tempo que o Shibata, para a espera ser só a do mais lento
    executor = ThreadPoolExecutor(max_workers=1)
    futuro_nagumo = executor.submit(buscar_nagumo_turbo_total, termo)
    executor.shutdown(wait=False)

    # --- PROCESSAMENTO SHIBATA ---
    raw_shibata, erro_shibata = buscar_shibata(termos_busca)

    vistos_shibata = set()
    shibata_final = []
    for p in raw_shibata:
        pid = p.get('id')
        if pid and pid not in vistos_shibata and p.get("disponivel", True):
            vistos_shibata.add(pid)
            desc = p.get('descricao', '')
            if all(k in remover_acentos(desc) for k in palavras_chave):
                oferta = p.get('oferta') or {}
                preco_oferta = oferta.get('preco_oferta')
                preco_base = p.get('preco') or 0
                preco_final = float(preco_oferta) if (p.get('em_oferta') and preco_oferta) else float(preco_base)

                p['url_final'] = f"https://www.loja.shibata.com.br/produto/{p.get('produto_id')}/{slugify(desc)}"

                unidade_sigla = p.get('unidade_sigla')
                if unidade_sigla and unidade_sigla.lower() == "grande": unidade_sigla = None
                p['preco_str'] = formatar_preco_shibata(preco_final, p.get('quantidade_unidade_diferente'), unidade_sigla)
                p['preco_final'] = preco_final

                val_metro, _ = calcular_precos_papel(desc, preco_final)
                _, val_folha = calcular_preco_papel_toalha(desc, preco_final)
                val_unidade, _ = calcular_preco_unidade(desc, preco_final)

                if val_unidade is None:
                    match_ps = re.search(r"/\s*([\d.,]+)\s*(kg|g|l|ml)", p['preco_str'].lower())
                    if match_ps:
                        try:
                            q = float(match_ps.group(1).replace(",", "."))
                            u = match_ps.group(2).lower()
                            if u == "g": q /= 1000
                            elif u == "ml": q /= 1000
                            if q > 0: val_unidade = preco_final / q
                        except: pass

                val_item = None
                if re.search(r'1\s*d[uú]zia', desc.lower()):
                    val_item = preco_final / 12
                else:
                    match_contavel = re.search(r'(\d+)\s*(unidades?|ovos?)\b', desc.lower())
                    if match_contavel:
                        try:
                            qtd = int(match_contavel.group(1))
                            if qtd > 1:
                                val_item = preco_final / qtd
                        except: pass

                candidatos = [v for v in [val_metro, val_folha, val_unidade] if v is not None and v > 0]
                if not candidatos and val_item is not None and val_item > 0:
                    candidatos = [val_item]
                p['sort_val'] = min(candidatos) if candidatos else preco_final

                shibata_final.append(p)
    shibata_final = sorted(shibata_final, key=lambda x: x['sort_val'] or 999)

    # --- PROCESSAMENTO NAGUMO TURBO ---
    nagumo_final = futuro_nagumo.result()

    return shibata_final, nagumo_final, erro_shibata

def iniciar_busca(termo):
    """Dispara a busca no servidor; ela termina mesmo com o celular em outro app"""
    executor = ThreadPoolExecutor(max_workers=2)
    futuro_mercados = executor.submit(processar_mercados, termo)

    def atacadao_depois():
        wait([futuro_mercados])  # só começa quando Shibata e Nagumo terminam, sem disputar com eles
        return buscar_atacadao(termo)

    busca = (futuro_mercados, executor.submit(atacadao_depois))
    executor.shutdown(wait=False)
    return busca

# --- INTERFACE STREAMLIT ---
st.set_page_config(page_title="Preços Mercados", page_icon="🛒", layout="wide")

st.markdown("""
    <style>
        /* Layout geral */
        .block-container {
            padding-top: 0.3rem !important;
            padding-bottom: 0 !important;
            padding-left: 0.75rem !important;
            padding-right: 0.75rem !important;
            overflow: hidden;
        }
        footer { visibility: hidden; }
        #MainMenu { visibility: hidden; }
        header[data-testid="stHeader"] { display: none; }
        div, span, strong, small { font-size: 0.75rem !important; }
        img { max-width: 100px; height: auto; }
        input[type="text"] { font-size: 0.8rem !important; }

        /* Produto */
        .product-container { display: flex; align-items: flex-start; gap: 10px; }
        .product-image { min-width: 80px; max-width: 80px; flex-shrink: 0; }
        .product-info { flex: 1 1 auto; min-width: 0; word-break: break-word; overflow-wrap: break-word; }
        hr.product-separator { border: none; border-top: 1px solid #eee; margin: 10px 0; }
        .info-cinza { color: gray; font-size: 0.8rem; }

        /* ===== ABAS FIXAS + CONTEÚDO ROLÁVEL ===== */

        /* Impede que a página inteira role */
        section[data-testid="stMain"] {
            overflow: hidden !important;
            height: 100vh !important;
        }

        /* Barra de pesquisa fica acima das abas — posição fixa via fluxo normal */
        [data-testid="stTextInputRootElement"] {
            position: sticky;
            top: 0;
            z-index: 200;
            background: var(--background-color, #0e1117);
            padding-bottom: 4px;
        }

        /* Lista continua com a cor normal enquanto uma nova busca carrega */
        [data-stale="true"] { opacity: 1 !important; transition: none !important; }

        /* Mesmo espaço pequeno acima e abaixo do "Buscando nos mercados..." */
        .stElementContainer:has([data-testid="stSpinner"]) { margin-top: -0.7rem !important; margin-bottom: -0.45rem !important; }
        /* Sem busca, mesmo espaço que há entre o texto "Digite o nome" e a pesquisa */
        .stElementContainer:has(input.aba-radio) { display: none !important; }
        .stElementContainer:has(.abas) { margin-top: -0.25rem !important; }

        /* Caixa de busca: envia só com Enter */
        [data-testid="stForm"] { border: none !important; padding: 0 !important; }
        [data-testid="stFormSubmitButton"], [data-testid="InputInstructions"] { display: none !important; }
        .stElementContainer:has([data-testid="stFormSubmitButton"]) { display: none !important; }

        /* Abas próprias: o navegador controla a troca sozinho, sem depender do Streamlit */
        input.aba-radio { display: none; }
        .abas { display: flex; gap: 2px; border-bottom: 2px solid #444; }
        .abas label {
            flex: 1 1 auto; display: flex; justify-content: center; align-items: center;
            white-space: nowrap; cursor: pointer; margin: 0; padding: 8px 2px;
            color: #888; font-weight: 500; font-size: 0.7rem;
            border: 1px solid transparent; border-bottom: 3px solid transparent;
            border-radius: 6px 6px 0 0;
            user-select: none; -webkit-tap-highlight-color: transparent;
        }
        .abas label::after { font-size: 0.7rem; }

        /* Abas escondidas não deixam vão: todas as listas começam na mesma altura */
        [data-testid="stLayoutWrapper"]:has(> [class*="st-key-painel_"]) { display: contents !important; }

        /* Conteúdo de cada aba — rola independentemente */
        [class*="st-key-painel_"] {
            display: none !important;
            overflow-y: auto !important;
            flex-wrap: nowrap !important;
            -webkit-overflow-scrolling: touch;
            max-height: calc(100vh - 130px) !important;
            padding: 6px 4px 12px 4px;
            scrollbar-width: thin;
            scrollbar-color: gray transparent;
        }
        [class*="st-key-painel_"] > * { flex-shrink: 0; }

        /* Aba escolhida (sem escolha ainda = Todos) */
        .stApp:has(#aba-todos:checked) .st-key-painel_todos, .stApp:not(:has(.aba-radio:checked)) .st-key-painel_todos { display: flex !important; }
        .stApp:has(#aba-todos:checked) .abas label[for="aba-todos"], .stApp:not(:has(.aba-radio:checked)) .abas label[for="aba-todos"] {
            color: #FFD600; font-weight: 800; background: rgba(255,214,0,0.1);
            border-color: #444; border-bottom-color: #FFD600; }
        .stApp:has(#aba-shibata:checked) .st-key-painel_shibata { display: flex !important; }
        .stApp:has(#aba-shibata:checked) .abas label[for="aba-shibata"] {
            color: #FFD600; font-weight: 800; background: rgba(255,214,0,0.1);
            border-color: #444; border-bottom-color: #FFD600; }
        .stApp:has(#aba-nagumo:checked) .st-key-painel_nagumo { display: flex !important; }
        .stApp:has(#aba-nagumo:checked) .abas label[for="aba-nagumo"] {
            color: #FFD600; font-weight: 800; background: rgba(255,214,0,0.1);
            border-color: #444; border-bottom-color: #FFD600; }
        .stApp:has(#aba-atacadao:checked) .st-key-painel_atacadao { display: flex !important; }
        .stApp:has(#aba-atacadao:checked) .abas label[for="aba-atacadao"] {
            color: #FFD600; font-weight: 800; background: rgba(255,214,0,0.1);
            border-color: #444; border-bottom-color: #FFD600; }
    </style>
""", unsafe_allow_html=True)

st.markdown("<h6>🛒 Preços Mercados</h6>", unsafe_allow_html=True)
# Guarda os resultados no servidor: voltar para a página não pesquisa de novo
@st.cache_resource(ttl=1800, show_spinner=False)
def memoria_buscas_em_andamento():
    return {}

with st.form("busca", border=False):
    termo_digitado = st.text_input("🔎 Digite o nome do produto:", "Banana")
    enviado = st.form_submit_button("Buscar")
termo = termo_digitado.strip()

if termo:
    aviso = st.empty()  # spinner e erros, sempre logo abaixo da pesquisa

    # --- ABAS (aparecem antes dos itens) ---
    nomes = ["todos", "shibata", "nagumo", "atacadao"]
    st.markdown("".join(f"<input type='radio' class='aba-radio' name='aba' id='aba-{n}'/>" for n in nomes), unsafe_allow_html=True)
    barra_abas = st.empty()
    barra_abas.markdown(html_abas(st.session_state.get("totais")), unsafe_allow_html=True)
    tab_todos, tab_shibata, tab_nagumo, tab_atacadao = [st.container(key=f"painel_{n}") for n in nomes]

    # Primeira busca: as abas mostram só o texto de carregamento. O espaço reservado existe sempre,
    # para a lista anterior continuar na tela durante uma nova busca
    avisos_lista = []
    for painel in (tab_todos, tab_shibata, tab_nagumo, tab_atacadao):
        with painel:
            avisos_lista.append(st.empty())
        if "totais" not in st.session_state:
            avisos_lista[-1].markdown("<small>🛒 Carregando itens...</small>", unsafe_allow_html=True)

    memoria = memoria_buscas_em_andamento()
    if enviado:  # Enter: pesquisa de novo, com preços atualizados
        memoria.pop(termo, None)
        st.session_state["buscas_feitas"] = st.session_state.get("buscas_feitas", 0) + 1
    # Primeiro acesso: não reaproveita resultado pronto, busca de novo
    if "acesso_iniciado" not in st.session_state:
        st.session_state["acesso_iniciado"] = True
        anterior = memoria.get(termo)
        if anterior and all(f.done() for f in anterior):
            memoria.pop(termo, None)
    # Se a página reconectar no meio da busca, continua a mesma em vez de recomeçar
    busca = memoria.get(termo)
    if busca is None:
        if len(memoria) >= 30: memoria.clear()
        busca = memoria[termo] = iniciar_busca(termo)
    futuro_mercados, futuro_atacadao = busca

    if futuro_mercados.done():
        shibata_final, nagumo_final, erro_shibata = futuro_mercados.result()
    else:
        with aviso, st.spinner("⏳ Buscando nos mercados..."):
            shibata_final, nagumo_final, erro_shibata = futuro_mercados.result()

    if erro_shibata:
        aviso.error(f"Shibata indisponível: {erro_shibata}")

    # --- LISTA UNIFICADA (Shibata + Nagumo misturados, ordenados por preço) ---
    todos_produtos = []
    for p in shibata_final:
        todos_produtos.append({**p, 'source': 'shibata'})
    for p in nagumo_final:
        todos_produtos.append({**p, 'source': 'nagumo'})
    todos_produtos.sort(key=lambda x: x.get('sort_val', 999))

    nagumo_lista  = [p for p in todos_produtos if p['source'] == 'nagumo']
    shibata_lista = [p for p in todos_produtos if p['source'] == 'shibata']

    st.session_state["totais"] = (len(todos_produtos), len(shibata_lista), len(nagumo_lista))
    barra_abas.markdown(html_abas(st.session_state["totais"]), unsafe_allow_html=True)

    # Aviso de carregamento (substitui o resultado da busca anterior)
    with tab_atacadao:
        area_atacadao = st.empty()
        area_atacadao.markdown("<small>⏳ Carregando itens do Atacadão...</small>", unsafe_allow_html=True)
    titulo_atacadao = st.empty()
    titulo_atacadao.markdown(estilo_aba_atacadao(), unsafe_allow_html=True)

    for aviso_lista in avisos_lista:
        aviso_lista.empty()

    with tab_todos:
        render_lista(todos_produtos)

    with tab_nagumo:
        render_lista(nagumo_lista)

    with tab_shibata:
        render_lista(shibata_lista)

    # --- ROLAR PARA O TOPO SOMENTE EM NOVA BUSCA ---
    rolar_listas_para_o_topo("mercados")

    # --- ATACADÃO: preenchido por último, com o restante já na tela ---
    atacadao_lista, erro_atacadao = futuro_atacadao.result()
    if erro_shibata or erro_atacadao:
        memoria.pop(termo, None)  # busca com falha não fica guardada

    with area_atacadao.container():
        if erro_atacadao:
            st.error(f"Atacadão indisponível: {erro_atacadao}")
        if atacadao_lista or not erro_atacadao:
            render_lista_atacadao(atacadao_lista)

    titulo_atacadao.markdown(estilo_aba_atacadao(len(atacadao_lista)), unsafe_allow_html=True)
    rolar_listas_para_o_topo("atacadao")  # a lista do Atacadão chega depois das outras
