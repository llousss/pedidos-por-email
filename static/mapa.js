'use strict';
// Mapa da frota (templates/mapa.html). Usa as funções de app.js (api, el, avisar, tempoRelativo, copiarTexto...)
// e o Leaflet de static/vendor. Texto do ERP entra só por textContent/createElement.

const STATUS_MAPA = [
  ['livre', 'Livres'], ['agendado', 'Com PV agendada'], ['carregar', 'Indo carregar'], ['viagem', 'Em viagem'],
  ['descarga', 'Na descarga'], ['atraso', 'Atrasados'], ['manutencao', 'Manutenção'], ['sinal', 'Sem sinal'],
];
const ROTULO_STATUS = Object.fromEntries(STATUS_MAPA);
// Rótulo curto dos chips do placar (o painel é estreito)
const CURTO_STATUS = { livre: 'Livres', agendado: 'PV agendada', carregar: 'Indo carregar', viagem: 'Em viagem',
                       descarga: 'Descarga', atraso: 'Atrasados', manutencao: 'Manutenção' };
// Os 7 status somam a frota; "sem sinal" é à parte (um veículo em viagem pode estar sem sinal).
const STATUS_PLACAR = STATUS_MAPA.filter(([s]) => s !== 'sinal');
const ATENCAO_INICIAL = 8;  // itens de "Pedem atenção" antes do "Ver todos"
// Anéis de alcance em volta da coleta: 30 min e 1 h a 55 km/h, em linha reta (estrada = linha reta x 1,25).
const ANEIS_KM = [[22, '30 min'], [44, '1 h']];
// Grupos da fila "Para programar", na ordem de urgência (a vencida vai por último, recolhida).
const DIAS = [['hoje', 'Hoje'], ['amanha', 'Amanhã'], ['depois', 'Próximos dias'], ['semdata', 'Sem data'], ['atrasada', 'Coleta vencida']];
// Período da fila pela data da COLETA (?coleta= na URL). O ?dias= continua sendo a janela dos e-mails, igual ao Encaixe.
const PERIODOS_COLETA = [['hoje', 'Hoje', 1], ['3dias', '3 dias', 3], ['7dias', '7 dias', 7]];
const PERIODO_PADRAO = '7dias';
// Blocos e grupos recolhíveis do painel (aberto = true); o que o usuário mudar fica no localStorage.
const CHAVE_ABERTOS = 'mapa.abertos';
const ABERTOS_PADRAO = { frota: true, programar: true, atencao: true, 'g-hoje': true, 'g-amanha': true, 'g-depois': true,
                         'g-semdata': true, 'g-atrasada': false, 'c-bloq': false, 'c-desc': false };
const ZOOM_PLACAS = 9;      // abaixo disso o veículo é só um ponto colorido (a placa aparece ao passar o mouse)
const ZOOM_CIDADE = 10;     // a partir daqui a pílula do veículo mostra também a cidade da última posição
const ZOOM_MAX_NUCLEO = 11; // "Centralizar na frota" nunca aproxima mais que isto (com poucos veículos juntos ficaria no quarteirão)
const ZOOM_SEM_GRUPO = 13;  // a partir daqui nada se agrupa
const TOP_CAND = 8;         // candidatos da carga mostrados no painel e numerados no mapa (o resto fica no Encaixe)
// Período da coleta, como frase (a procura de carga para um veículo usa o mesmo período da fila)
const FRASE_PERIODO = { hoje: 'hoje', '3dias': 'nos próximos 3 dias', '7dias': 'nos próximos 7 dias' };
const LIMITE_BUSCA = 5;     // resultados por grupo no menu da busca (o total aparece no título do grupo)

function iniciarMapa() {
  const dados = JSON.parse(document.getElementById('dados-mapa').textContent);
  const pickups = new Set(dados.pickups);
  const lado = document.querySelector('[data-mapa-lado]');
  const lido = document.querySelector('[data-mapa-lido]');
  const busca = document.getElementById('mapa-busca');
  const selBase = document.getElementById('mapa-base');
  const chkTerceiros = document.getElementById('mapa-terceiros');
  const chipsFiltro = document.querySelector('[data-filtros-ativos]');
  const marcado = (id, padrao) => { const c = document.getElementById(id); return c ? c.checked : padrao; };
  // Filtros que vieram na URL (link copiado, F5): ?base= &terceiros=1 &status= &coleta= &q= (ver urlDoEstado)
  const doEndereco = new URLSearchParams(location.search);
  const periodoUrl = doEndereco.get('coleta');
  const statusUrl = doEndereco.get('status');
  const estado = { veiculos: [], coletas: [], semLocal: 0, lidaEm: null, sel: null, carga: null, sug: null,
                   filtro: STATUS_MAPA.some(([s]) => s === statusUrl) ? statusUrl : null,
                   termo: (doEndereco.get('q') || '').trim().slice(0, 60),  // texto que filtra o mapa (busca > "Filtrar o mapa")
                   periodoEmails: null,
                   rastro: null, rota: null, trecho: null, linhasCand: new Map(), primeira: true,
                   periodo: PERIODOS_COLETA.some(([p]) => p === periodoUrl) ? periodoUrl : PERIODO_PADRAO,
                   abertos: lerAbertos(), rolagemResumo: 0,
                   // fluxo da carga (F2): confirmação inline do "Usar", gravação, próximo passo e PV feita
                   confirmar: null, salvando: false, erroUsar: null, executando: false, feito: null, usadaAqui: null,
                   procura: null, porqueAbertos: new Set(), realcada: null,
                   abertaEm: null };  // {id, t}: quando a carga foi aberta no painel (tempo até escolher, relatório de uso)
  if (selBase && doEndereco.get('base')) {  // a lista de bases só chega com a frota: a do link entra já (montarBases mantém)
    selBase.append(el('option', { value: doEndereco.get('base'), text: nomeProprio(doEndereco.get('base')) }));
    selBase.value = doEndereco.get('base');
  }
  if (chkTerceiros && doEndereco.get('terceiros') === '1') chkTerceiros.checked = true;
  if (!dados.tv) lado.setAttribute('tabindex', '-1');  // a busca manda o foco para o painel (as setas e o Esc do painel valem)
  // Endereço (ver urlDoEstado): semPush grava a seleção com replaceState (abrir o que o enderecoço pede, refazer a carga)
  let semHistorico = false;
  const semPush = (fn) => { semHistorico = true; try { return fn(); } finally { semHistorico = false; } };
  const semPorcento = (h) => { try { return decodeURIComponent(h); } catch (_) { return h; } };
  const gaveta = document.getElementById('simulacao');  // "Simulação — isto seria gravado" (base.html)
  if (gaveta) gaveta.querySelector('[data-fechar-simulacao]').addEventListener('click', fecharSimulacao);

  const escuro = window.matchMedia && matchMedia('(prefers-color-scheme: dark)').matches;
  const caixaMapa = document.getElementById('mapa');
  // TV: ninguém mexe (sem botões de zoom nem teclado no mapa; os marcadores não respondem a clique nem foco)
  const mapa = L.map(caixaMapa, { zoomControl: false, keyboard: !dados.tv }).setView([-23.05, -46.95], 8);
  if (!dados.tv) L.control.zoom({ zoomInTitle: 'Aproximar', zoomOutTitle: 'Afastar' }).addTo(mapa);
  // O OpenStreetMap responde "Access blocked" a pedido sem Referer, e o sistema manda Referrer-Policy: same-origin
  // (app.py): só as imagens do fundo levam a origem do sistema (http://servidor:porta/, sem caminho).
  L.tileLayer(escuro && dados.tiles.escuro ? dados.tiles.escuro : dados.tiles.claro,
    { attribution: dados.tiles.atribuicao, maxZoom: 18, subdomains: 'abcd', referrerPolicy: 'strict-origin-when-cross-origin' }).addTo(mapa);
  caixaMapa.classList.add(escuro && !dados.tiles.escuro ? 'mapa-escurecido' : 'mapa-neutro');
  // O Leaflet só remede a caixa no resize da janela. A altura do mapa também muda sem ele (o topo quebra linha e
  // --alto-topo é medido depois; a aba "PCs/PVs recentes" entra/sai do topo no celular, depois do resize): sem remedir,
  // o enquadramento (fitBounds/setView) e os tiles usam o tamanho velho.
  if (window.ResizeObserver) new ResizeObserver(() => mapa.invalidateSize({ debounceMoveend: true })).observe(caixaMapa);
  const camada = {
    cercas: L.layerGroup(), destinos: L.layerGroup().addTo(mapa), rastro: L.layerGroup().addTo(mapa),
    rota: L.layerGroup().addTo(mapa), candidatos: L.layerGroup().addTo(mapa), trecho: L.layerGroup().addTo(mapa),
    coletas: L.layerGroup().addTo(mapa),
    veiculos: L.layerGroup().addTo(mapa),
  };
  // TV: as placas são escritas direto no mapa, num painel próprio (ver desenharEtiquetasTV), acima dos losangos de carga
  let camadaTV = null;
  if (dados.tv) {
    mapa.createPane('tvEtiquetas').style.zIndex = 640;
    camadaTV = el('div', { class: 'tv-etiquetas', 'aria-hidden': 'true' });
    mapa.getPane('tvEtiquetas').append(camadaTV);
    mapa.on('zoomstart', () => { camadaTV.hidden = true; });  // o Leaflet não escala o painel no zoom: some e é refeito no fim
    mapa.on('moveend', () => { desenharEtiquetasTV(); painelTV(); });
  }

  // ---- legenda (canto do mapa): agrupada igual ao painel; aberta em tela grande (>= 1280 px de largura e >= 900 px de
  // altura: em janela baixa ela cobriria metade do mapa) ou como o usuário deixou
  const legenda = L.control({ position: 'bottomleft' });
  legenda.onAdd = () => {
    const item = (amostra, texto) => el('li', {}, amostra, el('span', { text: texto }));
    const amostraCarga = (classe, texto) => el('i', { class: `coleta-marca legenda-carga ${classe}` }, el('span', { text: texto }));
    const aberta = dados.tv ? false : (estado.abertos.legenda ?? (window.innerWidth >= 1280 && window.innerHeight >= 900));
    const caixa = el('details', { class: 'mapa-legenda', open: aberta },
      el('summary', { text: 'Legenda' }),
      el('h4', { text: 'Veículos (bolinha na cor do status)' }),
      el('ul', { class: 'duas' }, ...STATUS_PLACAR.map(([s, r]) => item(el('i', { class: `vei-dot st-${s}` }), r))),
      el('ul', {},
        item(amostraSemSinal(), 'Tracejado e sinal cortado: sem sinal há mais de 2 h'),
        item(el('i', { class: 'amostra-andando', text: '›' }), 'Andando (acima de 5 km/h)'),
        item(el('i', { class: 'vei-num', text: '1' }), 'Posição no ranking da carga aberta'),
        item(el('i', { class: 'grupo-vei mini com-atraso', style: 'background: conic-gradient(var(--st-livre) 0 60%, var(--st-atraso) 60% 100%)' },
          el('span', { text: '5' }), el('b', { class: 'grupo-alerta', text: '!' })), 'Grupo de veículos; "!" = tem atrasado')),
      el('h4', { text: 'Cargas sem veículo (losango)' }),
      el('ul', { class: 'duas' },
        item(amostraCarga('dia-hoje', 'H'), 'Coleta hoje'), item(amostraCarga('dia-amanha', 'A'), 'Coleta amanhã'),
        item(amostraCarga('dia-depois', '28'), 'Dia da coleta'), item(amostraCarga('dia-semdata', '?'), 'Sem data'),
        item(amostraCarga('dia-atrasada', '24'), 'Vazado: vencida'),
        item(el('i', { class: 'coleta-marca legenda-carga dia-amanha' }, el('span', { text: 'A' }), el('b', { class: 'coleta-qtd', text: '3' })), 'Várias no local')),
      el('h4', { text: 'Linhas e áreas' }),
      el('ul', {},
        item(el('i', { class: 'traco rota' }), 'Rota do veículo escolhido (cor do status dele)'),
        item(el('i', { class: 'traco rota reta' }), 'Rota aproximada (linha reta)'),
        item(el('span', { class: 'amostra-cd' }, el('i', { class: 'ponto-rota coleta', text: 'C' }), el('i', { class: 'ponto-rota destino', text: 'D' })), 'Coleta e destino da PV atual'),
        item(el('i', { class: 'traco candidato' }), 'Candidato até a coleta (reta)'),
        item(el('i', { class: 'traco trecho' }), 'Candidato escolhido, por estrada'),
        item(el('i', { class: 'amostra-anel', text: '1 h' }), 'Anéis de 30 min e 1 h da coleta'),
        item(el('i', { class: 'traco rastro' }), 'Rastro (bolinha = parada)'),
        item(el('i', { class: 'traco destino' }), 'Linha até o destino (carregados)'),
        item(el('i', { class: 'amostra-cerca' }), 'Cerca de cliente'),
        item(el('i', { class: 'amostra-cerca patio' }), 'Cerca de pátio')));
    caixa.addEventListener('toggle', () => { if (caixa.open !== aberta || estado.abertos.legenda !== undefined) { estado.abertos.legenda = caixa.open; guardarAbertos(estado.abertos); } });
    L.DomEvent.disableClickPropagation(caixa);
    L.DomEvent.disableScrollPropagation(caixa);
    return caixa;
  };
  if (!dados.tv) legenda.addTo(mapa);  // na TV, o placar da faixa de cima faz as vezes de legenda (cor + nome)

  // ---- mapa vazio por causa dos filtros: avisa no próprio mapa (nunca some tudo em silêncio) e oferece limpar
  let caixaVazio = null;
  const avisoVazio = L.control({ position: 'topright' });
  avisoVazio.onAdd = () => {
    caixaVazio = el('div', { class: 'mapa-vazio', role: 'status', hidden: true });
    L.DomEvent.disableClickPropagation(caixaVazio);  // o clique não chega ao document: o botão é ligado aqui
    caixaVazio.addEventListener('click', (ev) => { if (ev.target.closest('[data-limpar-filtros]')) limparFiltros(); });
    return caixaVazio;
  };
  if (!dados.tv) avisoVazio.addTo(mapa);
  function mostrarVazio(desenhados) {
    if (!caixaVazio) return;
    const vazio = !desenhados && estado.veiculos.some((v) => noMapa(v) && daFrota(v));
    caixaVazio.hidden = !vazio;
    if (!vazio) return;
    const filtros = filtrosAtivos().filter(([k]) => k !== 'coleta' && k !== 'terceiros');  // esses não escondem veículo
    caixaVazio.replaceChildren(el('b', { text: estado.termo ? `Nada encontrado para “${estado.termo}”` : 'Nenhum veículo com estes filtros' }),
      filtros.length ? el('span', { class: 'sutil', text: filtros.map(([, , t]) => t).join(' · ') }) : null,
      filtros.length ? el('button', { type: 'button', class: 'botao peq', 'data-limpar-filtros': true, text: 'Limpar filtros' }) : null);
  }

  // ---- filtros
  const daFrota = (v) => !v.terceiro || (chkTerceiros && chkTerceiros.checked);
  const noFiltro = (v, s) => (s === 'sinal' ? v.sem_sinal : v.status === s);
  const noMapa = (v) => !v.sem_posicao;
  const separar = (texto) => semAcentoMapa(texto).split(/\s+/).filter(Boolean);
  const termosBusca = () => separar(estado.termo);
  const casa = (texto, termos) => termos.every((t) => texto.includes(t));
  const pvsDoVeiculo = (v) => [v.pv, ...(v.proximas || [])].filter(Boolean);
  // O filtro de texto do mapa acha o veículo pelos dados dele e pelas PVs (número, destino, local de coleta).
  const textoDoVeiculo = (v) => semAcentoMapa([v.placa, v.placa_carreta, v.motorista, v.frota,
    ...pvsDoVeiculo(v).flatMap((p) => [p.codigo, p.destino, p.coleta_nome])].join(' '));
  const baseEscolhida = () => (selBase ? selBase.value : '');
  // Recorte = terceiros + base + texto filtrado: o que o placar conta e o mapa desenha (o quadro escolhido filtra só o mapa).
  // (noRecorteCom: com outro texto, para contar quantos ficariam ao filtrar; noRecorte vai direto em .filter())
  const noRecorteCom = (v, termos) => {
    if (!daFrota(v)) return false;
    if (baseEscolhida() && v.base !== baseEscolhida()) return false;
    return !termos.length || casa(textoDoVeiculo(v), termos);
  };
  const noRecorte = (v) => noRecorteCom(v, termosBusca());
  const visivel = (v) => noMapa(v) && noRecorte(v) && (!estado.filtro || noFiltro(v, estado.filtro));

  function escolherFiltro(s) {
    estado.filtro = !s || estado.filtro === s ? null : s;
    filtrosMudaram();
    desenharVeiculos();
    mostrarPainel();
  }

  // ---- filtros ativos: um chip por filtro na barra (o ✕ tira só ele) e "Limpar tudo"; ficam na URL (replaceState)
  function filtrosAtivos() {
    const lista = [];
    if (baseEscolhida()) lista.push(['base', null, `Base: ${nomeProprio(baseEscolhida())}`]);
    if (estado.filtro) lista.push(['status', estado.filtro, `Só ${ROTULO_STATUS[estado.filtro].toLowerCase()}`]);
    if (estado.termo) lista.push(['termo', null, `Busca: “${estado.termo}”`]);
    if (chkTerceiros && chkTerceiros.checked) lista.push(['terceiros', null, 'Com terceiros']);
    if (estado.periodo !== PERIODO_PADRAO) {
      lista.push(['coleta', null, `Coleta: ${(PERIODOS_COLETA.find(([p]) => p === estado.periodo) || [])[1].toLowerCase()}`]);
    }
    return lista;
  }
  function desenharChips() {
    if (!chipsFiltro) return;
    const lista = filtrosAtivos();
    chipsFiltro.hidden = !lista.length;
    chipsFiltro.replaceChildren(...lista.map(([chave, status, texto]) => el('button', { type: 'button', class: 'chip-filtro',
      'data-tirar': chave, 'aria-label': `Tirar o filtro ${texto}`, title: 'Tirar este filtro' },
    status ? el('i', { class: `vei-dot st-${status}`, 'aria-hidden': 'true' }) : null, el('span', { text: texto }),
    el('b', { 'aria-hidden': 'true', text: '✕' }))),
    ...(lista.length > 1 ? [el('button', { type: 'button', class: 'link mapa-limpar-tudo', 'data-limpar-filtros': true, text: 'Limpar tudo' })] : []));
  }
  function filtrosMudaram() { gravarFiltros(); desenharChips(); }

  function tirarFiltro(chave) {
    if (chave === 'status') escolherFiltro(null);
    else if (chave === 'coleta') escolherPeriodo(PERIODO_PADRAO);
    else if (chave === 'terceiros' && chkTerceiros) { chkTerceiros.checked = false; chkTerceiros.dispatchEvent(new Event('change')); }
    else {
      if (chave === 'base' && selBase) selBase.value = '';
      if (chave === 'termo') estado.termo = '';
      redesenharRecorte();
    }
  }
  // "Limpar tudo" / "Limpar filtros": volta ao padrão (todas as bases, sem terceiros, sem status, sem texto, 7 dias)
  function limparFiltros() {
    if (selBase) selBase.value = '';
    estado.filtro = null; estado.termo = '';
    if (estado.periodo !== PERIODO_PADRAO) { estado.periodo = PERIODO_PADRAO; desenharColetas(); }
    if (chkTerceiros && chkTerceiros.checked) { chkTerceiros.checked = false; chkTerceiros.dispatchEvent(new Event('change')); }
    redesenharRecorte();
  }

  // ---- agrupamento por distância na tela (de longe, muitos pontos no mesmo lugar viram um só)
  function agrupar(itens, raioPx) {
    const zoom = mapa.getZoom();
    if (zoom >= ZOOM_SEM_GRUPO) return itens.map((i) => [i]);
    const grupos = [];
    itens.forEach((i) => {
      const p = mapa.project([i.lat, i.lon], zoom);
      const g = grupos.find((x) => x.p.distanceTo(p) < raioPx);
      if (g) g.itens.push(i); else grupos.push({ p, itens: [i] });
    });
    return grupos.map((g) => g.itens);
  }

  function abrirGrupo(itens, painel) {
    const limites = L.latLngBounds(itens.map((i) => [i.lat, i.lon]));
    const pertos = mapa.project(limites.getNorthEast(), mapa.getZoom()).distanceTo(mapa.project(limites.getSouthWest(), mapa.getZoom())) < 4;
    if (mapa.getZoom() >= 12 || pertos) painel(itens);  // no mesmo lugar (pátio, cliente): lista no painel
    else enquadrar(limites.pad(0.4), { maxZoom: Math.min(mapa.getZoom() + 3, 14) });
  }

  // ---- veículos
  // O que o marcador do veículo mostra (a assinatura decide se o ícone precisa ser refeito na leitura seguinte)
  function formaVeiculo(v) {
    const candidato = estado.sug && estado.sug.porPlaca.get(v.placa);
    const num = candidato && candidato.posicao <= TOP_CAND ? candidato.posicao : null;
    const classes = [`st-${v.status}`];
    if (v.sem_sinal) classes.push('sem-sinal');
    if (v.placa === estado.sel) classes.push('sel');
    if (estado.sug && !num) classes.push('apagado');
    if (v.placa === estado.realcada) classes.push('realce');
    const ponto = mapa.getZoom() < ZOOM_PLACAS && v.placa !== estado.sel && !num;
    const andando = (v.velocidade || 0) > 5;
    const cidade = !ponto && mapa.getZoom() >= ZOOM_CIDADE ? cidadeCurta(v.cidade) : '';
    return { ponto, classes: classes.join(' '), num, andando, cidade,
             assinatura: `${ponto ? 'p' : 'm'}|${classes.join(' ')}|${num || ''}|${andando ? 1 : 0}|${cidade}` };
  }
  // Atrasado leva "!" (não só o vermelho): na bolinha de longe e na pílula com a placa
  function iconeVeiculo(v, f) {
    const atraso = v.status === 'atraso';
    if (f.ponto) {
      return L.divIcon({ html: el('div', { class: `vei-dot grande ${f.classes}`, text: atraso ? '!' : null }), className: 'icone-livre', iconSize: null });
    }
    const div = el('div', { class: `vei-marca ${f.classes}` }, el('i', { class: 'vei-ponto' }), el('span', { text: v.placa }),
      f.cidade ? el('span', { class: 'vei-cidade', text: f.cidade }) : null,
      atraso ? el('b', { class: 'vei-alerta', 'aria-hidden': 'true', text: '!' }) : null,
      v.sem_sinal ? el('i', { class: 'ico-sem-sinal', 'aria-hidden': 'true' }) : null,
      f.andando ? el('span', { class: 'vei-andando', 'aria-hidden': 'true', text: '›' }) : null,
      f.num ? el('b', { class: 'vei-num', text: String(f.num) }) : null);
    return L.divIcon({ html: div, className: 'icone-livre', iconSize: null });
  }

  // Tooltip próprio (o title nativo não aparece no toque): o Leaflet abre no hover, no foco e no toque/clique.
  // Função: o "há X min" é calculado na hora em que abre.
  const resumoVeiculo = (v) => [v.placa, v.status_texto, v.sem_sinal ? 'sem sinal' : null, v.motorista].filter(Boolean).join(' · ');
  function dicaVeiculo(v) {
    const desde = v.posicao_em ? tempoRelativo(v.posicao_em) || `em ${quando(v.posicao_em)}` : null;
    return el('div', { class: 'dica-mapa' },
      el('div', {}, el('b', { class: 'mono', text: v.placa }), v.terceiro ? el('span', { class: 'sutil', text: ' · terceiro' }) : null),
      el('div', { text: v.motorista || 'Sem motorista fixo' }),
      el('div', { class: `dica-status st-${v.status}` }, el('i', { class: `vei-dot st-${v.status}` }), el('span', { text: v.status_texto })),
      v.cidade ? el('div', { text: `Em ${cidadeComUf(v.cidade)}` }) : null,
      v.sem_sinal ? el('div', { class: 'dica-alerta', text: `Sem sinal: última posição ${desde || 'sem hora'}` })
        : el('div', { class: 'sutil', text: desde ? `Posição ${desde}` : 'Posição do cadastro (sem hora)' }));
  }

  function iconeGrupoVeiculos(itens) {
    const n = itens.length;
    let acumulado = 0;
    const fatias = STATUS_PLACAR.map(([s]) => {
      const qtd = itens.filter((v) => v.status === s).length;
      if (!qtd) return null;
      const de = acumulado;
      acumulado += (qtd / n) * 100;
      return `var(--st-${s}) ${de.toFixed(1)}% ${acumulado.toFixed(1)}%`;
    }).filter(Boolean);
    const atrasados = itens.some((v) => v.status === 'atraso');  // anel e "!" vermelhos: não depende de achar a fatia
    const cidade = cidadeDoGrupo(itens);  // de longe, a etiqueta diz onde o grupo está sem precisar do fundo do mapa
    return L.divIcon({ html: el('div', { class: `grupo-vei${atrasados ? ' com-atraso' : ''}`, style: `background: conic-gradient(${fatias.join(', ')})` },
      el('span', { text: String(n) }), atrasados ? el('b', { class: 'grupo-alerta', 'aria-hidden': 'true', text: '!' }) : null,
      cidade ? el('small', { class: 'grupo-cidade', text: cidade }) : null),
    className: 'icone-livre', iconSize: null });
  }

  function dicaGrupo(grupo) {
    const conta = STATUS_PLACAR.map(([s, r]) => [r, grupo.filter((v) => v.status === s).length]).filter(([, n]) => n);
    const semSinal = grupo.filter((v) => v.sem_sinal).length;
    const cidades = new Map();
    grupo.forEach((v) => { const c = cidadeCurta(v.cidade) || 'cidade não informada'; cidades.set(c, (cidades.get(c) || 0) + 1); });
    const porCidade = [...cidades.entries()].sort((a, b) => b[1] - a[1]);
    return el('div', { class: 'dica-mapa' }, el('b', { text: `${grupo.length} veículos aqui` }),
      el('div', { class: 'sutil', text: porCidade.slice(0, 4).map(([c, q]) => `${c} ${q}`).join(' · ') + (porCidade.length > 4 ? ` · +${porCidade.length - 4} cidades` : '') }),
      ...conta.map(([r, n]) => el('div', { class: r === 'Atrasados' ? 'dica-alerta' : null, text: `${r}: ${n}` })),
      semSinal ? el('div', { class: 'sutil', text: `${semSinal} sem sinal` }) : null,
      el('div', { class: 'sutil', text: 'Clique para ver' }));
  }

  // ---- marcadores por diff: cada marcador tem uma chave (v:PLACA, g:PLACAS, c:ID, cg:IDS) e a assinatura do que o ícone
  // mostra. A cada leitura, tecla ou zoom, o que já existe com a mesma chave só anda (setLatLng) e troca o ícone se a
  // assinatura mudou; o que saiu é tirado; só o que é novo é criado. Os grupos (pizza) entram no mesmo diff pela lista
  // de placas: grupo que ganhou ou perdeu um veículo é outra chave (recriado); grupo igual fica onde está.
  // Fora da ordem do Tab (keyboard: false): pelo teclado, o caminho é a busca e as listas do painel.
  // existentes: chave -> { m, assinatura, dados } (dados = o veículo/grupo/cargas de agora, para o clique e o tooltip)
  function sincronizar(grupoCamada, existentes, itens) {
    const vistos = new Set();
    itens.forEach((it) => {
      vistos.add(it.chave);
      let e = existentes.get(it.chave);
      if (!e) {
        e = { m: L.marker(it.ponto, { icon: it.icone(), keyboard: false, interactive: !dados.tv, riseOnHover: true, zIndexOffset: it.z }),
              assinatura: it.assinatura, dados: it.dados };
        it.ligar(e.m, e);
        grupoCamada.addLayer(e.m);
        existentes.set(it.chave, e);
      } else {
        e.dados = it.dados;
        const p = e.m.getLatLng();
        if (p.lat !== it.ponto[0] || p.lng !== it.ponto[1]) e.m.setLatLng(it.ponto);
        if (e.assinatura !== it.assinatura) { e.m.setIcon(it.icone()); e.assinatura = it.assinatura; }
        if (e.m.options.zIndexOffset !== it.z) e.m.setZIndexOffset(it.z);
        if (e.m.getTooltip() && e.m.isTooltipOpen()) e.m.getTooltip().update();  // (a TV não tem tooltip)  // tooltip aberto: o texto acompanha (há X min, status)
      }
      const icone = e.m.getElement();  // nome para o leitor de tela (o marcador é um div sem texto)
      if (icone && icone.getAttribute('aria-label') !== it.rotulo) icone.setAttribute('aria-label', it.rotulo);
    });
    existentes.forEach((e, chave) => { if (!vistos.has(chave)) { grupoCamada.removeLayer(e.m); existentes.delete(chave); } });
  }
  const centro = (itens) => { const c = L.latLngBounds(itens.map((i) => [i.lat, i.lon])).getCenter(); return [c.lat, c.lng]; };

  const marcVeiculos = new Map();
  const marcadores = new Map();  // placa -> marcador solto (realce do candidato, tooltip do escolhido no toque)
  const semHover = window.matchMedia && matchMedia('(hover: none)').matches;
  function ligarVeiculo(m, e) {
    const placa = e.dados.placa;
    if (!dados.tv) m.bindTooltip(() => dicaVeiculo(e.dados), { direction: 'top', offset: [0, -10], className: 'dica' });
    m.on('click', () => selecionarVeiculo(placa));
    // candidato da carga aberta: acende a linha dele no painel (e vice-versa)
    m.on('mouseover', () => { if (estado.sug && estado.sug.porPlaca.has(placa)) realcar(placa, true); });
    m.on('mouseout', () => { if (estado.realcada === placa) realcar(placa, false); });
  }
  function ligarGrupoVeiculos(m, e) {
    if (!dados.tv) m.bindTooltip(() => dicaGrupo(e.dados), { direction: 'top', offset: [0, -18], className: 'dica' });
    m.on('click', () => abrirGrupo(e.dados, painelGrupo));
  }
  function itemVeiculo(v) {
    const f = formaVeiculo(v);
    return { chave: `v:${v.placa}`, ponto: [v.lat, v.lon], dados: v, assinatura: f.assinatura, icone: () => iconeVeiculo(v, f),
             z: v.placa === estado.realcada ? 2000 : (v.placa === estado.sel ? 1000 : 0), rotulo: resumoVeiculo(v), ligar: ligarVeiculo };
  }
  function itemGrupoVeiculos(grupo) {
    const atraso = grupo.some((v) => v.status === 'atraso');
    return { chave: `g:${grupo.map((v) => v.placa).sort().join(',')}`, ponto: centro(grupo), dados: grupo,
             assinatura: STATUS_PLACAR.map(([s]) => grupo.filter((v) => v.status === s).length).join(',') + `|${cidadeDoGrupo(grupo)}`,
             icone: () => iconeGrupoVeiculos(grupo), z: 0, rotulo: `${grupo.length} veículos${atraso ? ', com atrasado' : ''}: abrir a lista`,
             ligar: ligarGrupoVeiculos };
  }

  function desenharVeiculos() {
    camada.destinos.clearLayers();
    const todos = estado.veiculos.filter(visivel);
    mostrarVazio(todos.length);
    if (dados.tv) { desenharEtiquetasTV(); return; }
    // o escolhido e os candidatos da carga escolhida ficam sempre soltos
    const solto = (v) => v.placa === estado.sel || (estado.sug && (estado.sug.porPlaca.get(v.placa) || {}).posicao <= TOP_CAND);
    const soltos = todos.filter(solto);
    const resto = todos.filter((v) => !solto(v));
    // 40 px: o grupo leva a etiqueta da cidade embaixo, e grupos mais perto que isso encavalariam as etiquetas
    sincronizar(camada.veiculos, marcVeiculos, agrupar(resto, 40).concat(soltos.map((v) => [v]))
      .map((grupo) => (grupo.length === 1 ? itemVeiculo(grupo[0]) : itemGrupoVeiculos(grupo))));
    marcadores.clear();
    marcVeiculos.forEach((e, chave) => { if (chave.startsWith('v:')) marcadores.set(e.dados.placa, e.m); });
    mostrarFora();
    if (marcado('cam-destinos', false)) {  // só quem já carregou: a linha reta até o destino da entrega
      todos.filter((v) => v.pv && v.pv.carregado && v.pv.ponto && v.placa !== estado.sel).forEach((v) => camada.destinos.addLayer(
        L.polyline([[v.lat, v.lon], v.pv.ponto], { className: 'linha-destino', interactive: false })));
    }
  }

  // ---- cargas sem veículo
  const urgencia = (dia) => DIAS.findIndex(([d]) => d === dia);
  const temPonto = (c) => c.lat !== null && c.lat !== undefined && c.lon !== null && c.lon !== undefined;
  const diasDoPeriodo = () => (PERIODOS_COLETA.find(([p]) => p === estado.periodo) || PERIODOS_COLETA[2])[2];
  const noPeriodo = (c) => coletaNoPeriodo(c.coleta.data, diasDoPeriodo());
  // No mapa: só quem tem coordenada; do período escolhido (vencidas só com a camada ligada). A carga aberta no painel
  // fica no mapa mesmo depois de receber placa em outra tela (o painel explica).
  const coletasVisiveis = () => estado.coletas.filter((c) => temPonto(c) && (c.id === estado.carga
    || (!c.placa && (c.dia === 'atrasada' ? marcado('cam-vencidas', false) : noPeriodo(c)))));

  function dicaCargas(grupo) {
    if (grupo.length === 1) {
      const c = grupo[0];
      return el('div', { class: 'dica-mapa' }, el('b', { text: `${c.cliente || '—'} → ${c.destino || '—'}` }),
        el('div', { text: `Coleta ${c.dia === 'atrasada' ? 'vencida: ' : ''}${c.coleta.texto}${c.local ? ` em ${c.local}` : ''}` }),
        c.peso || c.pedido ? el('div', { class: 'sutil', text: [c.peso, c.pedido].filter(Boolean).join(' · ') }) : null);
    }
    const conta = DIAS.map(([d, r]) => [r, grupo.filter((c) => c.dia === d).length]).filter(([, n]) => n);
    const locais = new Set(grupo.map((x) => x.local));
    return el('div', { class: 'dica-mapa' }, el('b', { text: `${grupo.length} cargas sem veículo${locais.size === 1 && grupo[0].local ? ` em ${grupo[0].local}` : ''}` }),
      el('div', { text: conta.map(([r, n]) => `${n} ${r.toLowerCase()}`).join(' · ') }), el('div', { class: 'sutil', text: 'Clique para ver' }));
  }

  const marcColetas = new Map();
  function ligarColetas(m, e) {
    if (!dados.tv) m.bindTooltip(() => dicaCargas(e.dados), { direction: 'top', offset: [0, -14], className: 'dica' });
    m.on('click', () => (e.dados.length === 1 ? selecionarCarga(e.dados[0].id) : abrirGrupo(e.dados, painelLocal)));
  }
  function desenharColetas() {
    const itens = marcado('cam-coletas', true) ? coletasVisiveis() : [];
    const escolhida = itens.filter((c) => c.id === estado.carga);
    sincronizar(camada.coletas, marcColetas, agrupar(itens.filter((c) => c.id !== estado.carga), 26).concat(escolhida.map((c) => [c])).map((grupo) => {
      // o losango mostra a carga mais urgente do grupo; a quantidade vai num selo no canto
      const c = grupo.slice().sort((a, b) => urgencia(a.dia) - urgencia(b.dia))[0];
      const sel = grupo.some((x) => x.id === estado.carga);
      const letra = letraDaCarga(c.dia, c.coleta.data);
      return { chave: grupo.length === 1 ? `c:${c.id}` : `cg:${grupo.map((x) => x.id).sort((a, b) => a - b).join(',')}`,
               ponto: centro(grupo), dados: grupo, assinatura: `${c.dia}|${letra}|${sel ? 1 : 0}|${grupo.length}`, z: sel ? 900 : 400,
               icone: () => L.divIcon({ html: el('div', { class: `coleta-marca dia-${c.dia}${sel ? ' sel' : ''}` }, el('span', { text: letra }),
                 grupo.length > 1 ? el('b', { class: 'coleta-qtd', text: String(grupo.length) }) : null), className: 'icone-livre', iconSize: null }),
               rotulo: grupo.length === 1 ? `Carga sem veículo: ${c.cliente || '—'} → ${c.destino || '—'}, coleta ${c.coleta.texto}`
                 : `${grupo.length} cargas sem veículo: abrir a lista`,
               ligar: ligarColetas };
    }));
    if (dados.tv && estado.lidaEm) desenharEtiquetasTV();  // os losangos são obstáculo para os cartões das placas
  }

  // ---- TV: a placa de cada veículo escrita no mapa, sem a pizza de grupo (de longe, na parede, ninguém vai clicar para
  // abrir um grupo). Veículos a menos de TV_JUNTOS px um do outro (pátio, mesma cidade) viram um cartão só: a cidade em
  // cima e as placas embaixo, atrasados primeiro. Cada veículo continua com a sua bolinha no lugar exato; o cartão procura
  // um lugar livre em volta (sem cobrir outro cartão, bolinha ou losango, sem sair da tela) e liga-se ao ponto por uma
  // linha. Tudo em pixels da tela: refeito a cada leitura e quando o enquadramento muda (a TV só muda a cada 5 min).
  const TV_JUNTOS = 34;
  const TV_MARGEM = 10;
  const SVG_NS = 'http://www.w3.org/2000/svg';
  const ordemTV = (a, b) => (b.status === 'atraso') - (a.status === 'atraso') || ordemPlaca(a, b);
  function cartaoTV(vs) {
    const cidade = cidadeDoGrupo(vs);
    const colunas = vs.length > 10 ? 3 : (vs.length > 4 ? 2 : 1);
    return el('div', { class: `tv-etq${vs.some((v) => v.status === 'atraso') ? ' com-atraso' : ''}` },
      cidade ? el('small', { class: 'tv-etq-cidade', text: cidade }) : null,
      el('ul', { class: `tv-etq-placas col-${colunas}` }, ...vs.map((v) => el('li', { class: v.sem_sinal ? 'sem-sinal' : null },
        el('i', { class: `vei-dot st-${v.status}${v.sem_sinal ? ' sem-sinal' : ''}` }), el('span', { text: v.placa }),
        v.status === 'atraso' ? el('b', { class: 'vei-alerta', text: '!' }) : null))));
  }
  function desenharEtiquetasTV() {
    if (!camadaTV) return;
    const tam = mapa.getSize();
    const origem = mapa.containerPointToLayerPoint([0, 0]);
    camadaTV.style.transform = `translate(${origem.x}px, ${origem.y}px)`;
    camadaTV.hidden = false;
    const dentro = (p) => p.x >= 0 && p.y >= 0 && p.x <= tam.x && p.y <= tam.y;
    const pts = estado.veiculos.filter(visivel).map((v) => ({ v, p: mapa.latLngToContainerPoint([v.lat, v.lon]) })).filter((x) => dentro(x.p));
    // juntar por proximidade (encadeado: A perto de B e B perto de C = um cartão só)
    const pai = pts.map((_, i) => i);
    const raiz = (i) => (pai[i] === i ? i : (pai[i] = raiz(pai[i])));
    for (let i = 0; i < pts.length; i += 1) {
      for (let j = i + 1; j < pts.length; j += 1) if (pts[i].p.distanceTo(pts[j].p) < TV_JUNTOS) pai[raiz(j)] = raiz(i);
    }
    const porRaiz = new Map();
    pts.forEach((x, i) => { const r = raiz(i); if (!porRaiz.has(r)) porRaiz.set(r, []); porRaiz.get(r).push(x); });

    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('class', 'tv-linhas');
    svg.setAttribute('width', tam.x);
    svg.setAttribute('height', tam.y);
    camadaTV.replaceChildren(svg);
    // obstáculos: a bolinha de cada veículo e os losangos das cargas
    const caixa = (x, y, r) => ({ x1: x - r, y1: y - r, x2: x + r, y2: y + r });
    const pontos = pts.map((x) => caixa(x.p.x, x.p.y, 9));
    marcColetas.forEach((e) => { const p = mapa.latLngToContainerPoint(e.m.getLatLng()); if (dentro(p)) pontos.push(caixa(p.x, p.y, 19)); });
    const sobra = (a, b) => Math.max(0, Math.min(a.x2, b.x2) - Math.max(a.x1, b.x1)) * Math.max(0, Math.min(a.y2, b.y2) - Math.max(a.y1, b.y1));

    const grupos = [...porRaiz.values()].map((itens) => {
      const vs = itens.map((x) => x.v).sort(ordemTV);
      const no = cartaoTV(vs);
      camadaTV.append(no);
      const xs = itens.map((x) => x.p.x);
      const ys = itens.map((x) => x.p.y);
      return { itens, no, w: no.offsetWidth, h: no.offsetHeight, atraso: vs.some((v) => v.status === 'atraso'),
               c: L.point(xs.reduce((a, b) => a + b, 0) / xs.length, ys.reduce((a, b) => a + b, 0) / ys.length),
               bb: { x1: Math.min(...xs) - 9, y1: Math.min(...ys) - 9, x2: Math.max(...xs) + 9, y2: Math.max(...ys) + 9 } };
    });
    // os maiores (e os com atrasado) escolhem lugar primeiro
    grupos.sort((a, b) => (b.atraso - a.atraso) || (b.itens.length - a.itens.length));
    const postos = [];
    grupos.forEach((g) => {
      const { w, h, bb } = g;
      const cx = (bb.x1 + bb.x2) / 2;
      const cy = (bb.y1 + bb.y2) / 2;
      let melhor = null;
      [6, 24, 50, 90, 140, 200].some((d) => {
        const dd = d * 0.7;
        const opcoes = [[bb.x2 + d, cy - h / 2], [bb.x1 - d - w, cy - h / 2], [cx - w / 2, bb.y1 - d - h], [cx - w / 2, bb.y2 + d],
          [bb.x2 + dd, bb.y1 - dd - h], [bb.x2 + dd, bb.y2 + dd], [bb.x1 - dd - w, bb.y1 - dd - h], [bb.x1 - dd - w, bb.y2 + dd]];
        opcoes.forEach(([x, y]) => {
          const r = { x1: x, y1: y, x2: x + w, y2: y + h };
          const fora = x < TV_MARGEM || y < TV_MARGEM || r.x2 > tam.x - TV_MARGEM || r.y2 > tam.y - TV_MARGEM;
          const nota = (fora ? 1e7 : 0) + postos.reduce((s, o) => s + sobra(r, o) * 20, 0)
            + pontos.reduce((s, o) => s + sobra(r, o) * 5, 0) + d;
          if (!melhor || nota < melhor.nota) melhor = { r, nota };
        });
        return melhor.nota < 1000;  // achou lugar livre nesta distância: não vai mais longe
      });
      postos.push(melhor.r);
      g.no.style.left = `${Math.round(melhor.r.x1)}px`;
      g.no.style.top = `${Math.round(melhor.r.y1)}px`;
      // linha do ponto (centro das bolinhas) até a borda mais perto do cartão
      const px = Math.max(melhor.r.x1, Math.min(g.c.x, melhor.r.x2));
      const py = Math.max(melhor.r.y1, Math.min(g.c.y, melhor.r.y2));
      if (Math.hypot(px - g.c.x, py - g.c.y) > 8) {
        const linha = document.createElementNS(SVG_NS, 'line');
        [['x1', g.c.x], ['y1', g.c.y], ['x2', px], ['y2', py]].forEach(([k, val]) => linha.setAttribute(k, val.toFixed(1)));
        svg.append(linha);
      }
    });
    pts.forEach((x) => {  // bolinhas por cima das linhas
      const bola = document.createElementNS(SVG_NS, 'circle');
      bola.setAttribute('cx', x.p.x.toFixed(1));
      bola.setAttribute('cy', x.p.y.toFixed(1));
      bola.setAttribute('r', x.v.status === 'atraso' ? 8 : 6.5);
      bola.setAttribute('class', `st-${x.v.status}${x.v.sem_sinal ? ' sem-sinal' : ''}`);
      svg.append(bola);
    });
  }

  // ---- cercas (lidas uma vez, quando a camada é ligada)
  let cercasLidas = false;
  async function ligarCercas(ligar) {
    if (!ligar) { mapa.removeLayer(camada.cercas); return; }
    camada.cercas.addTo(mapa);
    if (cercasLidas) return;
    try {
      const r = await api('/api/mapa/cercas');
      r.cercas.forEach((c) => {
        const opcoes = { className: c.patio ? 'cerca-patio' : 'cerca-cliente', interactive: true };
        const forma = c.poligono ? L.polygon(c.poligono, opcoes) : L.circle(c.centro, { ...opcoes, radius: c.raio || 300 });
        forma.bindTooltip(c.nome || 'Cerca');
        camada.cercas.addLayer(forma);
      });
      cercasLidas = true;
    } catch (erro) { avisar(erro.message, true); }
  }

  // ---- painel lateral (itens null/false ficam de fora: replaceChildren escreveria "null")
  // chave = qual painel é ('resumo', 'veiculo:ABC1D23'...). Repintar o MESMO painel (leitura a cada minuto) mantém a
  // rolagem e o foco; trocar de painel começa do topo, e voltar ao resumo volta onde a pessoa estava na fila.
  const ATRIBUTOS_FOCO = ['data-recolher', 'data-periodo', 'data-carga', 'data-placa', 'data-rastro-placa', 'data-status',
    'data-rastro', 'data-sem-posicao', 'data-atencao-toda', 'data-copiar-placa', 'data-ver-periodo', 'data-fechar',
    'data-mostrar-terceiros', 'data-pedir-usar', 'data-confirmar', 'data-cancelar', 'data-acao-carga', 'data-procurar',
    'data-porque-sumario', 'data-copiar-link', 'data-limpar-filtros'];
  function seletorDoFoco(no) {
    const a = ATRIBUTOS_FOCO.find((x) => no.hasAttribute && no.hasAttribute(x));
    return a ? `[${a}="${CSS.escape(no.getAttribute(a))}"]` : null;
  }
  let assinaturaPainel = '';
  function pintar(chave, ...itens) {
    const lista = itens.filter(Boolean);
    const antes = lado.dataset.painel;
    const mesmo = antes === chave;
    // Mesmo painel com o mesmo conteúdo (a leitura de cada minuto sem nada novo no que aparece): não refaz nada, e o que a
    // pessoa está fazendo nele (foco, rolagem, seleção de texto, hover) fica como está. A assinatura é o próprio HTML.
    const assinatura = lista.map((n) => (n.nodeType === 1 ? n.outerHTML : String(n.textContent ?? n))).join('');
    if (mesmo && assinatura === assinaturaPainel) { atualizarAlca(); gravarSelecao(); return; }
    assinaturaPainel = assinatura;
    const rolagem = lado.scrollTop;
    const foco = mesmo && lado.contains(document.activeElement) ? seletorDoFoco(document.activeElement) : null;
    if (antes === 'resumo' && !mesmo) estado.rolagemResumo = rolagem;
    lado.replaceChildren(...lista);
    lado.dataset.painel = chave;
    if (mesmo) lado.scrollTop = rolagem;
    else lado.scrollTop = chave === 'resumo' ? estado.rolagemResumo : 0;
    if (foco) { const alvo = lado.querySelector(foco); if (alvo) alvo.focus({ preventScroll: true }); }
    if (!mesmo && chave !== 'resumo' && chave !== 'lendo' && chave !== 'erro') mostrarNaFolha();  // celular: abriu algo, a folha aparece
    atualizarAlca();
    gravarSelecao();  // o painel mostra outra coisa: o hash acompanha (o Voltar do navegador desfaz)
  }
  // A leitura automática pode repintar o painel? Sim, a não ser que o foco esteja num elemento do painel que o pintar()
  // não sabe devolver (link do Google Maps, "Abrir no Encaixe"): aí espera o foco sair, para não jogá-lo no <body>.
  // O próprio painel com o foco (depois de escolher na busca) pode: o foco fica nele.
  const podeRepintar = () => document.activeElement === lado || !lado.contains(document.activeElement)
    || Boolean(seletorDoFoco(document.activeElement));

  // Bloco recolhível: título é um botão (aria-expanded); o corpo some com hidden. O estado fica em estado.abertos
  // (e no localStorage), então a repintura a cada minuto não fecha o que a pessoa abriu.
  const aberto = (id) => estado.abertos[id] !== undefined ? estado.abertos[id] : ABERTOS_PADRAO[id] !== false;
  function recolhivel(id, nivel, titulo, extra, ...corpo) {
    const abre = aberto(id);
    return el('section', { class: `mapa-recolhe nivel-${nivel}` },
      el(nivel === 'bloco' ? 'h3' : 'h4', { class: 'mapa-recolhe-titulo' },
        el('button', { type: 'button', class: 'recolher', 'data-recolher': id, 'aria-expanded': String(abre), 'aria-controls': `mapa-r-${id}` },
          el('i', { class: 'seta', 'aria-hidden': 'true' }), el('span', { text: titulo }), extra ? el('span', { class: 'sutil', text: extra }) : null)),
      el('div', { id: `mapa-r-${id}`, class: 'mapa-recolhe-corpo', hidden: !abre }, ...corpo.filter(Boolean)));
  }
  function alternarRecolhido(botao) {
    const id = botao.dataset.recolher;
    estado.abertos[id] = !aberto(id);
    guardarAbertos(estado.abertos);
    botao.setAttribute('aria-expanded', String(estado.abertos[id]));
    const corpo = document.getElementById(botao.getAttribute('aria-controls'));
    if (corpo) corpo.hidden = !estado.abertos[id];
  }
  const linhaInfo = (rotulo, valor) => (valor ? [el('dt', { text: rotulo }), el('dd', { text: valor })] : []);
  const fechar = () => el('button', { type: 'button', class: 'botao discreto peq mapa-fechar', 'data-fechar': true, 'aria-label': 'Fechar', text: '✕' });
  const quando = (iso) => (iso ? quandoIso(iso.replace('T', ' ')) : '');

  // Vencimentos chegando entram em "Pedem atenção" (amarelo); "sem motorista fixo" não: é o normal de muitos veículos.
  const avisosDeAtencao = (v) => v.avisos.filter((a) => !a.startsWith('Sem motorista'));
  const ordemPlaca = (a, b) => a.placa.localeCompare(b.placa);

  function listaAtencao(recorte) {
    const vermelhos = recorte.filter((v) => v.status === 'atraso' || v.bloqueios.length)
      .sort((a, b) => (b.status === 'atraso') - (a.status === 'atraso') || ordemPlaca(a, b))
      .map((v) => ({ v, nivel: 'vermelho', motivo: [v.status === 'atraso' ? 'Viagem atrasada' : null, ...v.bloqueios].filter(Boolean).join(' · ') }));
    const amarelos = recorte.filter((v) => !(v.status === 'atraso' || v.bloqueios.length) && avisosDeAtencao(v).length)
      .sort(ordemPlaca).map((v) => ({ v, nivel: 'amarelo', motivo: avisosDeAtencao(v).join(' · ') }));
    return vermelhos.concat(amarelos);
  }

  // Uma carga da fila "Para programar" (também na lista de um grupo de losangos): cliente → destino, onde e quando
  // coleta, peso e tipo, e o botão que abre o ranking.
  function linhaCarga(c, comData) {
    const quandoColeta = c.dia === 'semdata' ? null : (comData ? c.coleta.texto : c.coleta.hora || 'sem hora');
    return el('li', { class: `carga-linha${c.id === estado.carga ? ' sel' : ''}` },
      el('i', { class: `coleta-marca mini dia-${c.dia}`, 'aria-hidden': 'true' }),
      el('div', { class: 'carga-texto' },
        el('b', { text: `${c.cliente || '—'} → ${c.destino || '—'}` }),
        el('span', { class: 'sutil', text: [quandoColeta, c.local ? `coleta em ${c.local}` : null, c.peso, c.pedido].filter(Boolean).join(' · ') }),
        temPonto(c) ? null : el('span', { class: 'etiqueta amarela', text: 'Sem coordenada do local: fora do mapa' }),
        c.placa ? el('span', { class: 'etiqueta cinza', text: `Com ${c.placa}: falta a PV` }) : null),
      dados.tv ? null : el('button', { type: 'button', class: 'botao peq', 'data-carga': c.id, text: c.placa ? 'Abrir carga' : 'Escolher veículo' }));
  }

  function blocoProgramar() {
    const abertas = estado.coletas.filter((c) => !c.placa);
    const vencidas = abertas.filter((c) => c.dia === 'atrasada');
    const futuras = abertas.filter((c) => c.dia !== 'atrasada');
    const noPer = futuras.filter(noPeriodo);
    const fora = futuras.length - noPer.length;
    const dias = diasDoPeriodo();
    const grupos = DIAS.filter(([d]) => d !== 'atrasada').map(([d, rotulo]) => [d, rotulo, noPer.filter((c) => c.dia === d)])
      // "Hoje" aparece mesmo vazio (responde "quantas de hoje faltam" sem procurar), se houver alguma carga na fila
      .filter(([d, , itens]) => itens.length || (d === 'hoje' && abertas.length));
    const seletor = dados.tv ? null : el('div', { class: 'mapa-periodo', role: 'group', 'aria-label': 'Período da coleta' },
      el('span', { class: 'sutil', text: 'Coleta:' }),
      ...PERIODOS_COLETA.map(([p, rotulo]) => el('button', { type: 'button', class: 'filtro', 'data-periodo': p,
        'aria-pressed': String(estado.periodo === p), text: rotulo })));
    const hoje = new Date();
    const limite = dataLocal(new Date(hoje.getFullYear(), hoje.getMonth(), hoje.getDate() + dias - 1));
    const lista = (itens, comData) => el('ul', { class: 'mapa-lista limpa cargas' }, ...itens.map((c) => linhaCarga(c, comData)));
    return recolhivel('programar', 'bloco', 'Para programar', `${noPer.length} sem veículo`,
      seletor,
      ...grupos.map(([d, rotulo, itens]) => recolhivel(`g-${d}`, 'grupo', `${rotulo} (${itens.length})`, null,
        itens.length ? lista(itens, d === 'depois') : el('p', { class: 'sutil', text: 'Nenhuma carga de hoje sem veículo.' }))),
      fora ? el('p', { class: 'sutil mapa-nota' }, `${fora} com coleta depois de ${limite.slice(8, 10)}/${limite.slice(5, 7)}, fora do período. `,
        dias < 7 ? el('button', { type: 'button', class: 'link', 'data-ver-periodo': '7dias', text: 'Ver 7 dias' }) : null) : null,
      vencidas.length ? recolhivel('g-atrasada', 'grupo', `Coleta vencida (${vencidas.length})`, null,
        el('p', { class: 'sutil mapa-nota', text: marcado('cam-vencidas', false) ? 'Coleta já passou e a carga continua sem veículo.'
          : 'Coleta já passou e a carga continua sem veículo. No mapa, só com Camadas › "Incluir as de coleta já vencida".' }),
        lista(vencidas, true)) : null,
      abertas.length ? null : el('p', { class: 'sutil', text: 'Nenhuma carga sem veículo nos e-mails do período.' }),
      estado.jaNoErp ? el('p', { class: 'sutil mapa-nota', text: `${estado.jaNoErp} ${estado.jaNoErp === 1
        ? 'carga dos e-mails já foi cadastrada direto no ERP e saiu' : 'cargas dos e-mails já foram cadastradas direto no ERP e saíram'} da lista.` }) : null);
  }

  function blocoAtencao(recorte) {
    const atencao = listaAtencao(recorte);
    if (!atencao.length) return null;
    const mostrar = estado.atencaoToda ? atencao : atencao.slice(0, ATENCAO_INICIAL);
    return recolhivel('atencao', 'bloco', 'Pedem atenção', `${atencao.length}`,
      el('ul', { class: 'mapa-lista limpa atencao-lista' }, ...mostrar.map(({ v, nivel, motivo }) => el('li', { class: `atencao-item ${nivel}` },
        el('div', { class: 'atencao-cab' }, el('i', { class: `vei-dot st-${v.status}${v.sem_sinal ? ' sem-sinal' : ''}` }),
          el('b', { class: 'mono', text: v.placa }), el('span', { class: 'motivo', text: motivo })),
        dados.tv ? null : el('div', { class: 'mapa-acoes' },
          el('button', { type: 'button', class: 'botao peq', 'data-placa': v.placa, text: noMapa(v) ? 'Ver no mapa' : 'Ver detalhes' }),
          noMapa(v) ? el('button', { type: 'button', class: 'botao peq discreto', 'data-rastro-placa': v.placa, text: 'Ver rastro 6 h' }) : null)))),
      atencao.length > ATENCAO_INICIAL ? el('button', { type: 'button', class: 'link mapa-ver-todos', 'data-atencao-toda': true,
        text: estado.atencaoToda ? 'Mostrar menos' : `Ver todos (${atencao.length})` }) : null);
  }

  function painelResumo() {
    if (dados.tv) { painelTV(); return; }
    const recorte = estado.veiculos.filter(noRecorte);
    const naTela = recorte.filter(noMapa);
    const semPosicao = recorte.filter((v) => !noMapa(v));
    const semSinal = naTela.filter((v) => v.sem_sinal).length;
    const totalFrota = estado.veiculos.filter((v) => daFrota(v) && noMapa(v)).length;
    const recortado = Boolean(baseEscolhida() || termosBusca().length);
    const conta = (s) => naTela.filter((v) => v.status === s).length;
    const hoje = estado.coletas.filter((c) => !c.placa && c.dia === 'hoje').length;
    // o que a alça da folha (celular) mostra com o painel fechado
    estado.resumoFolha = [`${naTela.length} no mapa`, conta('atraso') ? `${conta('atraso')} ${conta('atraso') === 1 ? 'atrasado' : 'atrasados'}` : null,
      hoje ? `${hoje} ${hoje === 1 ? 'carga' : 'cargas'} de hoje sem veículo` : null].filter(Boolean).join(' · ');
    // placar em chips (2-3 linhas, não 8 quadros altos); clicar filtra o mapa
    const placar = el('div', { class: 'mapa-placar' }, ...STATUS_PLACAR.map(([s, rotulo]) => {
      const n = conta(s);
      return el('button', {
        type: 'button', class: `placar-chip st-${s}${n ? '' : ' zero'}${s === 'atraso' && n ? ' alerta' : ''}`, 'data-status': s,
        'aria-pressed': String(estado.filtro === s), 'aria-label': `${n} ${rotulo.toLowerCase()}`,
        title: estado.filtro === s ? 'Mostrar todos' : `Mostrar só: ${rotulo.toLowerCase()}` },
      el('i', { class: `vei-dot st-${s}`, 'aria-hidden': 'true' }), el('b', { text: String(n) }), el('span', { text: CURTO_STATUS[s] }));
    }));
    const sinal = (semSinal || semPosicao.length) ? el('div', { class: 'mapa-sinal' },
      semSinal ? el('button', { type: 'button', class: 'linha-sinal', 'data-status': 'sinal', 'aria-pressed': String(estado.filtro === 'sinal'),
        title: estado.filtro === 'sinal' ? 'Mostrar todos' : 'Mostrar só os sem sinal' },
      amostraSemSinal(),
      el('span', {}, 'Destes, ', el('b', { text: String(semSinal) }), ` ${semSinal === 1 ? 'está' : 'estão'} sem sinal há mais de 2 h`)) : null,
      semPosicao.length ? el('button', { type: 'button', class: 'linha-sinal', 'data-sem-posicao': true },
        el('i', { class: 'vei-dot st-sinal sem-posicao' }),
        el('span', {}, el('b', { text: String(semPosicao.length) }), ` ${semPosicao.length === 1 ? 'veículo' : 'veículos'} sem posição nenhuma (fora do mapa)`)) : null) : null;
    pintar('resumo',
      estado.erroFrota ? el('p', { class: 'chip vermelho', text: estado.erroFrota }) : null,
      recolhivel('frota', 'bloco', dados.tv ? 'Frota agora' : 'Frota',
        `${naTela.length} ${naTela.length === 1 ? 'veículo' : 'veículos'} no mapa${recortado ? ` de ${totalFrota}` : ''}`,
        placar, sinal, dados.tv ? null : el('p', { class: 'sutil mapa-dica', text: 'Clique num status para filtrar o mapa.' })),
      blocoProgramar(),
      blocoAtencao(recorte),
      el('p', { class: 'mapa-rodape' }, el('a', { href: '/relatorios/mapa', text: 'Uso do mapa' })));
  }

  function painelSemPosicao() {
    const itens = estado.veiculos.filter((v) => noRecorte(v) && !noMapa(v)).sort(ordemPlaca);
    pintar('semposicao', el('div', { class: 'mapa-topo' }, el('h2', { text: `${itens.length} sem posição` }), fechar()),
      el('p', { class: 'sutil', text: 'Não aparecem no mapa: o rastreador nunca mandou posição e o cadastro do veículo não tem latitude e longitude.' }),
      itens.length ? el('ul', { class: 'mapa-lista limpa' }, ...itens.map((v) => el('li', {},
        el('button', { type: 'button', class: 'linha-lista', 'data-placa': v.placa }, el('i', { class: `vei-dot st-${v.status}` }),
          el('b', { class: 'mono', text: v.placa }), el('span', { class: 'sutil', text: [v.status_texto, v.motorista].filter(Boolean).join(' · ') })))))
        : el('p', { class: 'sutil', text: 'Nenhum veículo sem posição agora.' }));
  }

  // Lista de um grupo do mapa: fica em estado.lista para a leitura seguinte da frota não trocar pelo resumo.
  function painelGrupo(itens) {
    estado.sel = null;
    estado.lista = { tipo: 'grupo', placas: itens.map((v) => v.placa) };
    pintar(`grupo:${estado.lista.placas.join(',')}`, el('div', { class: 'mapa-topo' }, el('h2', { text: `${itens.length} veículos aqui` }), fechar()),
      el('ul', { class: 'mapa-lista limpa' }, ...itens.slice().sort((a, b) => a.placa.localeCompare(b.placa)).map((v) => el('li', {},
        el('button', { type: 'button', class: 'linha-lista', 'data-placa': v.placa }, el('i', { class: `vei-dot st-${v.status}` }),
          el('b', { class: 'mono', text: v.placa }), el('span', { class: 'sutil', text: [v.status_texto, cidadeCurta(v.cidade), v.motorista].filter(Boolean).join(' · ') }))))));
  }

  // A carga aberta no painel, e se ela ainda espera veículo (outra pessoa pode ter posto a placa em outra tela).
  const cargaAberta = () => (estado.carga ? estado.coletas.find((x) => x.id === estado.carga) || null : null);
  const podeUsar = () => { const c = cargaAberta(); return Boolean(c && !c.placa); };

  function caixaCandidato(placa, candidato, extra) {
    const c = cargaAberta();
    let acao = null;
    if (dados.tv) acao = null;
    else if (!podeUsar()) acao = el('span', { class: 'sutil', text: c && c.placa ? `A carga já tem veículo (${c.placa}).` : 'A carga já tem veículo.' });
    else if (estado.confirmar === placa) acao = caixaConfirmar(candidato, c);
    else acao = el('button', { type: 'button', class: 'botao primario peq', 'data-pedir-usar': placa, disabled: estado.salvando, text: 'Usar para esta carga' });
    return el('div', { class: 'mapa-candidato' }, el('b', { text: `${candidato.posicao}º candidato para a carga · nota ${candidato.nota}` }),
      el('span', { class: 'sutil', text: [candidato.livre, extra].filter(Boolean).join(' · ') }),
      motivoCurto(candidato) ? el('span', { class: 'cand-motivo', text: motivoCurto(candidato) }) : null, acao);
  }

  // "Usar" pede confirmação ali mesmo (não é modal): placa, motorista, carga e os avisos amarelos do candidato.
  function caixaConfirmar(k, c) {
    const quem = k.motorista ? ` (${nomeProprio(k.motorista)})` : '';
    return el('div', { class: 'mapa-confirmar', role: 'group', 'aria-label': 'Confirmar o veículo da carga' },
      el('p', {}, 'Mandar ', el('b', { class: 'mono', text: k.placa }), `${quem} para `,
        el('b', { text: `${(c && c.cliente) || '—'} → ${(c && c.destino) || '—'}` }), '?'),
      ...k.avisos.map((a) => el('p', { class: 'chip amarelo', text: a })),
      estado.erroUsar ? el('p', { class: 'chip vermelho', role: 'alert', text: estado.erroUsar }) : null,
      el('div', { class: 'mapa-acoes' },
        el('button', { type: 'button', class: 'botao primario peq', 'data-confirmar': k.placa, disabled: estado.salvando,
          text: estado.salvando ? 'Salvando…' : 'Confirmar' }),
        el('button', { type: 'button', class: 'botao peq discreto', 'data-cancelar': true, disabled: estado.salvando, text: 'Cancelar' })));
  }

  // Frase curta do porquê (a linha do candidato não cabe os chips): troca de tipo e o que mais pesou a favor.
  function motivoCurto(k) {
    const frases = [];
    if (k.troca) frases.push(`Troca de tipo ${k.partes.troca}`);
    if (k.viagens.remetente) frases.push(`Já fez este remetente ${k.viagens.remetente}×`);
    else if (k.viagens.tomador) frases.push(`Já fez este cliente ${k.viagens.tomador}×`);
    if (k.partes.proximidade >= 20) frases.push('Perto da coleta');
    return frases.slice(0, 2).join(' · ');
  }

  // Candidato que não veio na leitura da frota do mapa (leituras de momentos diferentes): o essencial, sem o mapa.
  function painelCandidatoForaDoMapa(k) {
    pintar(`veiculo:${k.placa}`,
      el('div', { class: 'mapa-topo' }, el('span', { class: 'placa-mapa mono', text: k.placa }), fechar()),
      el('div', {}, el('b', { text: k.motorista || 'Sem motorista fixo' }),
        el('div', { class: 'sutil', text: [k.frota, k.placa_carreta ? `carreta ${k.placa_carreta}` : null, k.base ? `base ${nomeProprio(k.base)}` : null, k.terceiro ? 'terceiro' : null].filter(Boolean).join(' · ') })),
      el('p', { class: 'chip cinza', text: 'Este veículo não está no mapa agora (sem posição na última leitura da frota).' }),
      ...k.avisos.map((a) => el('p', { class: 'chip amarelo', text: a })),
      caixaCandidato(k.placa, k, k.km !== null ? `${k.km} km até a coleta (estimado)` : null),
      el('div', { class: 'mapa-acoes' }, el('button', { type: 'button', class: 'botao peq', 'data-copiar-placa': k.placa, text: 'Copiar placa' }),
        botaoCopiarLink()));
  }

  // "Copiar link": a URL desta tela como está (filtros + o que está aberto), para mandar a um colega
  const botaoCopiarLink = () => (dados.tv ? null : el('button', { type: 'button', class: 'botao peq', 'data-copiar-link': true,
    title: 'Copiar o enderecoço desta tela, com os filtros e o que está aberto', text: 'Copiar link' }));

  // Placa do link (#placa-X) que não está na leitura da frota do mapa
  function painelPlacaFora(placa) {
    pintar(`placa-fora:${placa}`, el('div', { class: 'mapa-topo' }, el('span', { class: 'placa-mapa mono', text: placa }), fechar()),
      el('p', { class: 'chip amarelo', text: 'Esta placa não está no mapa: pode ser carreta, pickup, veículo inativo ou de fora da frota do Encaixe.' }),
      el('button', { type: 'button', class: 'botao peq', 'data-fechar': true, text: 'Voltar à fila' }));
  }

  function painelVeiculo(v) {
    const ultima = v.sem_posicao ? 'nenhuma: o rastreador nunca mandou posição'
      : v.posicao_em ? `${quando(v.posicao_em)} · ${v.velocidade || 0} km/h · ignição ${v.ignicao ? 'ligada' : 'desligada'}` : 'sem hora (posição do cadastro)';
    const candidato = estado.sug && estado.sug.porPlaca.get(v.placa);
    const horas = estado.rastro && estado.rastro.placa === v.placa ? estado.rastro.horas : null;
    const rota = estado.rota && estado.rota.placa === v.placa ? estado.rota : null;
    const trecho = estado.trecho && estado.trecho.placa === v.placa ? estado.trecho : null;
    let ateColeta = candidato && candidato.km !== null ? `${candidato.km} km até a coleta (estimado)` : null;
    if (trecho && trecho.carregando) ateColeta = 'calculando o caminho por estrada…';
    else if (trecho && trecho.rota) ateColeta = `${trecho.rota.km} km por estrada até a coleta · ~${duracaoMin(trecho.rota.minutos)}`;
    else if (trecho && ateColeta) ateColeta = `${ateColeta}: rota aproximada, em linha reta (${porQueAproximada(trecho.aproximada)})`;
    let textoRota = null;
    if (rota && rota.carregando) textoRota = 'calculando a rota…';
    else if (rota && rota.km !== null) textoRota = `${rota.km} km por estrada${rota.viaColeta ? ' (passando na coleta)' : ''}`;
    else if (rota && rota.pontos > 1) textoRota = `rota aproximada, em linha reta (${porQueAproximada(rota.aproximada)})`;
    const pdf = (codigo) => (dados.tv ? null : linkOrdemColeta(codigo));
    const proximas = v.proximas || [];
    pintar(`veiculo:${v.placa}`,
      el('div', { class: 'mapa-topo' }, el('span', { class: 'placa-mapa mono', text: v.placa }), fechar()),
      el('div', {}, el('b', { text: v.motorista || 'Sem motorista fixo' }),
        el('div', { class: 'sutil', text: [v.frota, v.placa_carreta ? `carreta ${v.placa_carreta}` : null, v.base ? `base ${nomeProprio(v.base)}` : null, v.terceiro ? 'terceiro' : null].filter(Boolean).join(' · ') })),
      contatoMotorista(v),
      el('div', { class: 'mapa-chips' }, el('span', { class: `chip st-${v.status}`, text: v.status_texto }),
        v.sem_sinal ? el('span', { class: 'chip cinza', text: 'Sem sinal há mais de 2 h' }) : null,
        v.sem_posicao ? el('span', { class: 'chip cinza', text: 'Sem posição: não aparece no mapa' }) : null),
      !daFrota(v) && chkTerceiros ? el('p', { class: 'chip amarelo' }, 'Terceiro: está escondido no mapa. ',
        el('button', { type: 'button', class: 'link', 'data-mostrar-terceiros': true, text: 'Mostrar terceiros' })) : null,
      daFrota(v) && noMapa(v) && !visivel(v) && !dados.tv ? el('p', { class: 'chip amarelo' }, 'Os filtros do mapa escondem este veículo. ',
        el('button', { type: 'button', class: 'link', 'data-limpar-filtros': true, text: 'Limpar filtros' })) : null,
      v.livre ? el('p', { class: `mapa-livre${v.pv ? '' : ' agora'}`, text: v.livre }) : null,
      el('dl', { class: 'mapa-dl' },
        ...linhaInfo('Onde está', v.cidade ? cidadeComUf(v.cidade) : (v.sem_posicao ? null : 'cidade não informada pelo rastreador')),
        ...(v.pv ? [el('dt', { text: 'PV atual' }), el('dd', {}, `${v.pv.codigo} → ${v.pv.destino || 'destino sem nome'} `, pdf(v.pv.codigo))] : []),
        ...linhaInfo('Coleta', v.pv && !v.pv.carregado ? [v.pv.coleta_nome, quando(v.pv.coleta)].filter(Boolean).join(' · ') : null),
        ...linhaInfo('Entrega', v.pv ? quando(v.pv.entrega) : null),
        ...linhaInfo('Rota', textoRota),
        ...(proximas.length ? [el('dt', { text: proximas.length === 1 ? 'Próxima PV' : 'Próximas PVs' }),
          el('dd', {}, el('ul', { class: 'mapa-proximas' }, ...proximas.map((x) => el('li', {},
            `${x.codigo} → ${x.destino || 'destino sem nome'}${x.coleta ? ` · coleta ${quando(x.coleta)}` : ''} `, pdf(x.codigo)))))] : []),
        ...linhaInfo('Última posição', ultima)),
      ...v.bloqueios.map((b) => el('p', { class: 'chip vermelho', text: `Bloqueado: ${b}` })),
      ...v.avisos.map((a) => el('p', { class: 'chip amarelo', text: a })),
      candidato ? caixaCandidato(v.placa, candidato, ateColeta) : null,
      v.sem_posicao ? null : el('div', { class: 'mapa-acoes' },
        el('span', { class: 'sutil', text: 'Rastro:' }),
        ...[2, 6, 24].map((h) => el('button', { type: 'button', class: 'filtro', 'data-rastro': h, 'aria-pressed': String(horas === h), text: `${h} h` }))),
      el('div', { class: 'mapa-acoes' },
        el('button', { type: 'button', class: 'botao peq', 'data-copiar-placa': v.placa, text: 'Copiar placa' }),
        v.sem_posicao ? null : el('a', { class: 'botao peq', href: `https://www.google.com/maps?q=${v.lat},${v.lon}`, target: '_blank', rel: 'noopener', text: 'Google Maps' }),
        botaoCopiarLink()),
      dados.tv ? null : el('button', { type: 'button', class: 'botao peq mapa-procurar', 'data-procurar': v.placa,
        text: estado.procura && estado.procura.placa === v.placa && !estado.procura.carregando ? 'Procurar carga de novo' : 'Procurar carga para este veículo' }),
      blocoProcura(v.placa));
  }

  // Por que a rota ficou em linha reta: o OSRM público estava com as vagas ocupadas (mapa.OSRM_VAGAS) ou não respondeu
  const porQueAproximada = (motivo) => (motivo === 'ocupado' ? 'o serviço de rotas está ocupado; abra de novo em instantes'
    : 'o serviço de rotas não respondeu');

  // Celular do motorista (MOTORISTAS.FONE_CELULAR): "Ligar" e "WhatsApp" só abrem o aparelho de quem clicou; nada sai do sistema.
  function contatoMotorista(v) {
    if (dados.tv || !v.contato) return null;
    const c = v.contato;
    return el('div', { class: 'mapa-contato' }, el('span', { class: 'mono', text: c.texto }),
      el('a', { class: 'botao peq', href: `tel:+${c.tel}`, text: 'Ligar' }),
      c.whatsapp ? el('a', { class: 'botao peq', href: `https://wa.me/${c.tel}`, target: '_blank', rel: 'noopener', text: 'WhatsApp' }) : null);
  }

  // "Procurar carga para este veículo": as cargas sem veículo do período em que ele fica entre os 8 primeiros.
  function blocoProcura(placa) {
    const p = estado.procura;
    if (!p || p.placa !== placa) return null;
    const frase = FRASE_PERIODO[p.periodo] || 'no período';  // o período da procura (a fila pode ter mudado depois)
    let corpo;
    if (p.carregando) corpo = [el('p', { class: 'sutil', text: 'Montando o ranking de cada carga sem veículo…' })];
    else if (p.erro) corpo = [el('p', { class: 'chip vermelho', text: p.erro })];
    else {
      const r = p.r;
      const resumo = !r.avaliadas ? `Nenhuma carga sem veículo com coleta ${frase}.`
        : r.cargas.length ? `Fica entre os ${r.top} primeiros em ${r.cargas.length} de ${r.avaliadas} cargas sem veículo com coleta ${frase} (e sem data).`
          : `Não fica entre os ${r.top} primeiros em nenhuma das ${r.avaliadas} cargas sem veículo com coleta ${frase} (e sem data).`;
      corpo = [el('p', { class: 'sutil mapa-nota', text: resumo }),
        r.cargas.length ? el('ul', { class: 'mapa-lista limpa cargas' }, ...r.cargas.map((x) => {
          const dia = diaDaColeta(x.coleta.data);
          return el('li', { class: 'carga-linha' }, el('i', { class: `coleta-marca mini dia-${dia}`, 'aria-hidden': 'true' }),
            el('div', { class: 'carga-texto' },
              el('b', { text: `${x.posicao}º · ${x.cliente || '—'} → ${x.destino || '—'}` }),
              el('span', { class: 'sutil', text: [dia === 'semdata' ? 'sem data' : x.coleta.texto, x.local ? `coleta em ${x.local}` : null, `nota ${x.nota}`,
                x.km !== null ? `${x.km} km até a coleta` : null].filter(Boolean).join(' · ') }),
              x.avisos.length ? el('span', { class: 'etiqueta amarela', text: x.avisos[0] + (x.avisos.length > 1 ? ` (+${x.avisos.length - 1})` : '') }) : null),
            el('button', { type: 'button', class: 'botao peq', 'data-carga': x.id, text: 'Abrir carga' }));
        })) : null];
    }
    return el('section', { class: 'mapa-procura', 'aria-label': 'Cargas para este veículo' },
      el('h3', { class: 'mapa-sub', text: 'Cargas para este veículo' }), ...corpo);
  }

  let controleProcura;
  async function procurarCargas(placa) {
    if (controleProcura) controleProcura.abort();
    controleProcura = new AbortController();
    const periodo = estado.periodo;
    estado.procura = { placa, periodo, carregando: true };
    mostrarPainel();
    const q = new URLSearchParams(dados.consulta);
    q.set('coleta_dias', String(diasDoPeriodo()));
    if (marcado('cam-vencidas', false)) q.set('vencidas', '1');
    if (chkTerceiros && chkTerceiros.checked) q.set('terceiros', '1');
    try {
      const r = await api(`/api/mapa/veiculo/${encodeURIComponent(placa)}/cargas?${q}`, { signal: controleProcura.signal });
      if (!estado.procura || estado.procura.placa !== placa) return;
      estado.procura = { placa, periodo, r };
    } catch (erro) {
      if (erro.name === 'AbortError' || !estado.procura || estado.procura.placa !== placa) return;
      estado.procura = { placa, periodo, erro: `Não consegui procurar: ${erro.message}` };
    }
    mostrarPainel();
  }

  function painelLocal(cargas) {
    estado.sel = null;
    estado.lista = { tipo: 'local', ids: cargas.map((c) => c.id) };
    const ordenadas = cargas.slice().sort((a, b) => urgencia(a.dia) - urgencia(b.dia));
    pintar(`local:${estado.lista.ids.join(',')}`, el('div', { class: 'mapa-topo' }, el('h2', { text: `${cargas.length} cargas sem veículo aqui` }), fechar()),
      cargas.length ? el('ul', { class: 'mapa-lista limpa cargas' }, ...ordenadas.map((c) => linhaCarga(c, true)))
        : el('p', { class: 'sutil', text: 'Estas cargas já receberam veículo ou saíram da lista.' }));
  }

  // A coleta do mapa no formato da linha da tela Veículos (o que proximoPassoCarga, de app.js, espera).
  const linhaDaColeta = (c) => ({ ...c, veiculo: { placa: c.placa, motorista: c.motorista } });
  // 'AAAA-MM-DDTHH:MM:SS' -> 'às 14:03' (hoje) ou 'em 24/11 às 14:03'
  const quandoFoi = (iso) => (iso.slice(0, 10) === dataLocal(new Date()) ? `às ${iso.slice(11, 16)}` : `em ${diaMesIso(iso)} às ${iso.slice(11, 16)}`);

  function painelCarga(c, r) {
    const cands = r ? r.candidatos.slice(0, TOP_CAND) : [];
    const minha = estado.usadaAqui && estado.usadaAqui.id === c.id && estado.usadaAqui.placa === c.placa;
    let quem = 'escolhida em outra tela';
    if (c.placa_por) quem = `por ${nomeProprio(c.placa_por.nome)}, ${quandoFoi(c.placa_por.quando)}`;
    const passo = c.placa ? el('section', { class: 'mapa-passo', 'aria-label': 'Próximo passo da carga' },
      el('p', { class: 'chip verde', text: minha ? `Você pôs ${c.placa} nesta carga. Agora falta a PC/PV:`
        : `Esta carga já recebeu a placa ${c.placa} (${quem}).` }),
      dados.tv ? null : proximoPassoCarga(linhaDaColeta(c), { ocupado: estado.executando, consulta: dados.consulta, links: ['veiculos'] }),
      ...(c.erros || []).map((t) => el('p', { class: 'chip vermelho', text: t })),
      ...(c.avisos || []).map((t) => el('p', { class: 'chip amarelo', text: t }))) : null;
    pintar(`carga:${c.id}`,
      el('div', { class: 'mapa-topo' }, el('h2', { text: `${c.cliente || '—'} → ${c.destino || '—'}` }), fechar()),
      el('dl', { class: 'mapa-dl' },
        ...linhaInfo('Coleta', [c.dia === 'atrasada' ? `vencida: ${c.coleta.texto}` : c.coleta.texto, c.local ? `em ${c.local}` : null].filter(Boolean).join(' · ')),
        ...linhaInfo('Carga', [c.pedido || 'tipo não informado', c.peso].filter(Boolean).join(' · ')),
        ...linhaInfo('PC', c.pc ? String(c.pc) : 'ainda sem PC'),
        ...linhaInfo('Referência', c.ref)),
      dados.tv ? null : el('div', { class: 'mapa-acoes mapa-links' },
        c.mensagem_id ? el('a', { href: `/mensagem/${c.mensagem_id}#carga-${c.id}`, text: 'E-mail de origem' }) : null,
        el('a', { href: `/encaixe?${dados.consulta}#carga-${c.id}`, text: 'Abrir no Encaixe' }),
        el('button', { type: 'button', class: 'link', 'data-copiar-link': true,
          title: 'Copiar o enderecoço desta tela, com os filtros e a carga aberta', text: 'Copiar link' })),
      temPonto(c) ? null : el('p', { class: 'chip amarelo', text: 'O local de coleta não tem latitude e longitude no ERP: a carga não aparece no mapa e a distância não conta na nota.' }),
      passo,
      estado.erroSug ? el('p', { class: 'chip vermelho', text: estado.erroSug }) : null,
      r || estado.erroSug ? null : el('p', { class: 'sutil', text: 'Montando o ranking…' }),
      // o aviso do servidor sobre o local sem coordenada já está no chip acima
      ...(r ? r.avisos.filter((a) => temPonto(c) || !a.startsWith('O local de coleta não tem latitude'))
        .map((a) => el('p', { class: 'chip amarelo', text: a })) : []),
      r ? el('h3', { class: 'mapa-sub', text: `Melhores candidatos (${r.candidatos.length} servem)` }) : null,
      r && cands.length ? el('ol', { class: 'mapa-lista limpa cands-mapa' }, ...cands.map((k, i) => linhaCandidato(k, i, c)))
        : (r ? el('p', { class: 'sutil', text: 'Nenhum veículo serve agora. Veja os bloqueados e os descartados abaixo.' }) : null),
      r && cands.length && !dados.tv ? el('p', { class: 'sutil mapa-dica', text: podeUsar() ? '↑ ↓ percorrem, Enter abre o veículo, 1 a 8 escolhem, Esc volta.'
        : '↑ ↓ percorrem, Enter abre o veículo, Esc volta.' }) : null,
      r && r.candidatos.length > TOP_CAND ? el('p', { class: 'sutil mapa-nota' }, `Mais ${r.candidatos.length - TOP_CAND} servem: `,
        el('a', { href: `/encaixe?${dados.consulta}#carga-${c.id}`, text: 'ver todos no Encaixe' })) : null,
      r && r.bloqueados.length ? recolhivel('c-bloq', 'grupo', `Bloqueados (${r.bloqueados.length})`, null,
        el('p', { class: 'sutil mapa-nota', text: 'Serviriam, mas têm algo vencido ou inativo no cadastro: resolva no ERP para poder usar.' }),
        el('ul', { class: 'mapa-lista limpa' }, ...r.bloqueados.map((k) => el('li', {},
          el('button', { type: 'button', class: 'linha-lista', 'data-placa': k.placa }, el('b', { class: 'mono', text: k.placa }),
            el('span', { class: 'sutil', text: `nota ${k.nota}` }), el('span', { class: 'motivo vermelho', text: k.bloqueios.join(' · ') })))))) : null,
      r && (r.descartados.length || r.descartados_tipo || r.terceiros_escondidos)
        ? recolhivel('c-desc', 'grupo', `Descartados (${r.descartados.length + r.descartados_tipo})`, null,
          el('ul', { class: 'mapa-lista desc-lista' },
            ...r.descartados.map((d) => el('li', {}, el('b', { class: 'mono', text: d.placa }), ` · ${[d.frota, d.motivo].filter(Boolean).join(' · ')}`)),
            r.descartados_tipo ? el('li', { class: 'sutil', text: `${r.descartados_tipo} veículo(s) de outro tipo` }) : null,
            r.terceiros_escondidos ? el('li', { class: 'sutil' }, `${r.terceiros_escondidos} terceiro(s) fora da lista. `,
              chkTerceiros ? el('button', { type: 'button', class: 'link', 'data-mostrar-terceiros': true, text: 'Mostrar terceiros' }) : null) : null)) : null);
  }

  // Um candidato da carga: número, placa, motorista, nota, distância, quando fica livre, base e o motivo curto;
  // "Por que essa nota" (os chips e as partes, iguais aos do Encaixe) abre ali mesmo; "Usar" pede confirmação.
  function linhaCandidato(k, i, c) {
    const usar = podeUsar() && !dados.tv;
    const porque = porqueNota(k);
    porque.open = estado.porqueAbertos.has(k.placa);
    porque.dataset.porque = k.placa;
    porque.querySelector('summary').dataset.porqueSumario = k.placa;
    porque.insertBefore(chipsCandidato(k), porque.children[1]);
    const motivo = motivoCurto(k);
    const classes = ['cand-mapa', i === 0 ? 'melhor' : '', estado.confirmar === k.placa ? 'confirmando' : '', estado.realcada === k.placa ? 'realce' : ''];
    return el('li', { class: classes.filter(Boolean).join(' '), 'data-cand-placa': k.placa },
      el('button', { type: 'button', class: 'cand-abrir', 'data-placa': k.placa, title: 'Abrir o veículo' },
        el('i', { class: 'cand-num', text: String(i + 1) }),
        el('span', { class: 'cand-texto' },
          el('span', { class: 'cand-l1' }, el('b', { class: 'mono', text: k.placa }),
            el('span', { text: k.motorista ? nomeProprio(k.motorista) : 'Sem motorista fixo' })),
          el('span', { class: 'sutil', text: [k.km !== null ? `${k.km} km até a coleta · ~${duracaoMin(k.tempo_min)}` : 'distância desconhecida', k.livre,
            k.base ? `base ${nomeProprio(k.base)}` : null, k.terceiro ? 'terceiro' : null].filter(Boolean).join(' · ') }),
          motivo ? el('span', { class: 'cand-motivo', text: motivo }) : null,
          k.avisos.length ? el('span', { class: 'etiqueta amarela', text: k.avisos[0] + (k.avisos.length > 1 ? ` (+${k.avisos.length - 1})` : '') }) : null),
        el('b', { class: 'cand-nota-mapa', 'aria-label': `nota ${k.nota}`, text: String(k.nota) })),
      usar && estado.confirmar !== k.placa ? el('button', { type: 'button', class: `botao peq${i === 0 ? ' primario' : ''}`, 'data-pedir-usar': k.placa,
        disabled: estado.salvando, text: `Usar (${i + 1})` }) : null,
      porque,
      usar && estado.confirmar === k.placa ? caixaConfirmar(k, c) : null);
  }

  // Depois do "Cadastrar PC + PV" / "Gerar PV" de verdade: a carga sai da fila; o painel mostra a PV e o PDF da ordem.
  function painelFeito(f) {
    pintar(`feito:${f.id}`, el('div', { class: 'mapa-topo' }, el('h2', { text: `${f.cliente || '—'} → ${f.destino || '—'}` }), fechar()),
      el('p', { class: 'chip verde', text: `PV ${f.pv} gerada para a PC ${f.pc}${f.placa ? ` com a placa ${f.placa}` : ''}.` }),
      el('div', { class: 'mapa-acoes' }, el('span', { class: 'sutil', text: 'Ordem de coleta:' }), linkOrdemColeta(f.pv)),
      el('div', { class: 'mapa-acoes' },
        el('a', { class: 'botao peq', href: `/veiculos?${dados.consulta}#carga-${f.id}`, text: 'Saída e WhatsApp na tela Veículos' }),
        el('button', { type: 'button', class: 'botao primario peq', 'data-fechar': true, text: 'Voltar à fila' })));
  }

  function painelCargaForaDaLista() {
    pintar('carga-fora', el('div', { class: 'mapa-topo' }, el('h2', { text: 'Carga fora da lista' }), fechar()),
      el('p', { class: 'chip amarelo', text: 'Esta carga não está mais entre as cargas sem veículo: pode ter recebido a PV, ter sido descartada ou estar fora do período.' }),
      el('button', { type: 'button', class: 'botao peq', 'data-fechar': true, text: 'Voltar à fila' }));
  }

  // Cargas de um link "Ver no mapa (N)" da fila de e-mails (#cargas-1,2): a lista, com as que já saíram avisadas
  function painelCargas(ids) {
    const achadas = ids.map((id) => estado.coletas.find((c) => c.id === id)).filter(Boolean);
    const faltam = ids.length - achadas.length;
    pintar(`cargas:${ids.join(',')}`, el('div', { class: 'mapa-topo' }, el('h2', { text: `Cargas do e-mail (${ids.length})` }), fechar()),
      achadas.length ? el('ul', { class: 'mapa-lista limpa cargas' }, ...achadas.map((c) => linhaCarga(c, true))) : null,
      faltam ? el('p', { class: 'sutil mapa-nota', text: `${faltam === 1 ? '1 carga já não está' : `${faltam} cargas já não estão`} entre as cargas sem PV `
        + 'deste período: recebeu PV, foi descartada ou é de pickup.' }) : null);
  }

  function mostrarPainel() {
    if (dados.tv) { painelTV(); return; }
    if (estado.sel) {
      const v = estado.veiculos.find((x) => x.placa === estado.sel);
      if (v) { painelVeiculo(v); return; }
      const k = estado.sug && estado.sug.porPlaca.get(estado.sel);
      if (k) { painelCandidatoForaDoMapa(k); return; }
      if (!estado.carga) { painelPlacaFora(estado.sel); return; }
    }
    if (estado.carga) {
      if (estado.feito && estado.feito.id === estado.carga) { painelFeito(estado.feito); return; }
      const c = cargaAberta();
      if (c) painelCarga(c, estado.sug && estado.sug.r);
      else painelCargaForaDaLista();
      return;
    }
    if (estado.lista === 'semposicao') { painelSemPosicao(); return; }
    if (estado.lista && estado.lista.tipo === 'cargas') { painelCargas(estado.lista.ids); return; }
    if (estado.lista && estado.lista.tipo === 'grupo') {
      painelGrupo(estado.veiculos.filter((v) => estado.lista.placas.includes(v.placa) && noMapa(v)));
      return;
    }
    if (estado.lista && estado.lista.tipo === 'local') {
      painelLocal(estado.coletas.filter((c) => estado.lista.ids.includes(c.id) && !c.placa));
      return;
    }
    painelResumo();
  }

  // ---- seleção
  // enquadrarRota = false: quem chamou vai enquadrar outra coisa (o rastro, por exemplo)
  function selecionarVeiculo(placa, voar = false, enquadrarRota = true) {
    mostrarNaFolha();
    if (estado.confirmar && estado.confirmar !== placa) { estado.confirmar = null; estado.erroUsar = null; }
    estado.sel = placa;
    camada.rastro.clearLayers(); estado.rastro = null;
    const v = estado.veiculos.find((x) => x.placa === placa);
    const candidato = Boolean(estado.carga && estado.sug && estado.sug.porPlaca.get(placa));
    if (v && noMapa(v) && voar && !candidato) centrar([v.lat, v.lon], Math.max(mapa.getZoom(), 11));
    desenharVeiculos();
    // no toque não há hover: o marcador foi refeito (fechou o tooltip do toque), então abre o do escolhido
    if (semHover && marcadores.has(placa)) marcadores.get(placa).openTooltip();
    mostrarPainel();
    desenharRota(placa, !candidato && enquadrarRota);  // candidato: o enquadramento é o do trecho até a coleta
    desenharTrecho(placa);
  }

  // O que falta da viagem atual, por estrada: posição -> coleta (se ainda não carregou) -> destino.
  async function desenharRota(placa, enquadrarRota = true) {
    camada.rota.clearLayers();
    const v = estado.veiculos.find((x) => x.placa === placa);
    if (!v || !v.pv || !noMapa(v)) { estado.rota = null; return; }
    estado.rota = { placa, carregando: true, km: null, pontos: 0 };
    mostrarPainel();
    try {
      const r = await api(`/api/mapa/rota/${encodeURIComponent(placa)}`);
      if (estado.sel !== placa) return;
      estado.rota = { placa, carregando: false, km: r.rota ? r.rota.km : null, pontos: r.pontos.length, aproximada: r.aproximada,
                      viaColeta: r.pontos.some((p) => p.tipo === 'coleta') };
      const linha = r.rota ? r.rota.linha : r.pontos.map((p) => [p.lat, p.lon]);
      if (linha.length > 1) {
        camada.rota.addLayer(L.polyline(linha, { className: `linha-rota st-${v.status}${r.rota ? '' : ' reta'}`, interactive: false }));
      }
      r.pontos.filter((p) => p.tipo !== 'veiculo').forEach((p) => camada.rota.addLayer(L.marker([p.lat, p.lon], {
        icon: L.divIcon({ html: el('div', { class: `ponto-rota ${p.tipo}`, text: p.tipo === 'coleta' ? 'C' : 'D' }), className: 'icone-livre', iconSize: null }),
        keyboard: false }).bindTooltip(p.rotulo, { direction: 'top', offset: [0, -12] })));
      if (enquadrarRota && linha.length > 1) enquadrar(L.latLngBounds(linha).pad(0.15), { maxZoom: 12 });  // a viagem inteira na tela
      mostrarPainel();
    } catch (erro) {
      estado.rota = null;
      mostrarPainel();
    }
  }

  // Candidato da carga escolhida: o caminho por estrada da partida dele até a coleta, no lugar da linha reta.
  // Só o escolhido: os 5 por estrada se sobrepõem nas mesmas vias e pesam no OSRM público.
  let pedidoTrecho = 0;
  function limparTrecho() {
    pedidoTrecho += 1;  // resposta que chegar depois é de uma escolha que já passou
    camada.trecho.clearLayers();
    const reta = estado.trecho && estado.linhasCand.get(estado.trecho.placa);
    if (reta && !camada.candidatos.hasLayer(reta)) camada.candidatos.addLayer(reta);
    estado.trecho = null;
  }

  async function desenharTrecho(placa) {
    limparTrecho();
    const c = estado.coletas.find((x) => x.id === estado.carga);
    const k = estado.sug && estado.sug.porPlaca.get(placa);
    if (!c || !k || !k.partida || !temPonto(c)) return;  // carga sem coordenada: não há para onde ligar
    const pedido = pedidoTrecho;
    estado.trecho = { placa, carregando: true, rota: null };
    const v = estado.veiculos.find((x) => x.placa === placa);
    enquadrar(L.latLngBounds([k.partida, [c.lat, c.lon], ...(v && noMapa(v) ? [[v.lat, v.lon]] : [])]).pad(0.2), { maxZoom: 12 });
    mostrarPainel();
    let rota = null;
    let aproximada = null;
    try {
      ({ rota, aproximada } = await api(`/api/mapa/trecho?de=${k.partida.join(',')}&para=${c.lat},${c.lon}`));
    } catch (erro) { rota = null; aproximada = 'sem_resposta'; }  // sem rota fica a linha reta e o painel avisa "rota aproximada"
    if (pedido !== pedidoTrecho) return;
    estado.trecho = { placa, carregando: false, rota, aproximada };
    if (rota) {
      const reta = estado.linhasCand.get(placa);
      if (reta) camada.candidatos.removeLayer(reta);
      camada.trecho.addLayer(L.polyline(rota.linha, { className: 'linha-trecho', interactive: false }));
    }
    mostrarPainel();
  }

  let controleSug;
  async function selecionarCarga(id) {
    mostrarNaFolha();
    limparTrecho();
    // refazer o ranking da mesma carga (Terceiros, Voltar) não zera o relógio; outra carga ou reabrir depois de fechar, sim
    if (!estado.abertaEm || estado.abertaEm.id !== id) estado.abertaEm = { id, t: performance.now() };
    estado.carga = id; estado.sel = null; estado.sug = null; estado.rota = null; estado.erroSug = null; estado.lista = null;
    estado.confirmar = null; estado.erroUsar = null; estado.feito = null; estado.porqueAbertos = new Set();
    camada.candidatos.clearLayers(); camada.rota.clearLayers();
    desenharColetas(); desenharVeiculos();
    const c = cargaAberta();
    if (!c) { painelCargaForaDaLista(); return; }
    painelCarga(c, null);
    await buscarSugestoes(id, false);
  }

  // Ranking da carga aberta. silencioso: refeito com a frota nova (mantém o veículo escolhido e não mexe no zoom).
  async function buscarSugestoes(id, silencioso) {
    if (controleSug) controleSug.abort();
    controleSug = new AbortController();
    try {
      const terceiros = chkTerceiros && chkTerceiros.checked ? '?terceiros=1' : '';
      const r = await api(`/api/carga/${id}/sugestoes${terceiros}`, { signal: controleSug.signal });
      const c = cargaAberta();
      if (estado.carga !== id || !c) return;
      const antes = silencioso && estado.sug ? (estado.sug.r.candidatos[0] || {}).placa : null;
      const porPlaca = new Map(r.candidatos.map((k, i) => [k.placa, { ...k, posicao: i + 1 }]));
      estado.sug = { r, porPlaca };
      estado.erroSug = null;
      if (estado.sel && !porPlaca.has(estado.sel)) limparTrecho();  // deixou de ser candidato: some o caminho até a coleta
      desenharCandidatos(c, r, !silencioso);
      desenharVeiculos();
      // veículo aberto antes de o ranking chegar (link #carga-N&placa-X, Voltar do navegador): agora há o caminho até a coleta
      if (!silencioso && estado.sel && porPlaca.has(estado.sel) && !estado.trecho) desenharTrecho(estado.sel);
      if (!silencioso || podeRepintar()) mostrarPainel();
      const agora = (r.candidatos[0] || {}).placa;
      if (antes && agora && antes !== agora && !c.placa && !avisoComAcaoNaTela()) avisar(`Com a frota atualizada, o 1º candidato agora é ${agora}.`);
    } catch (erro) {
      if (erro.name === 'AbortError') return;
      if (silencioso) return;  // a carga continua com o ranking anterior; tenta de novo na próxima leitura
      estado.erroSug = `Não consegui montar o ranking: ${erro.message}`;
      mostrarPainel();
    }
  }

  // Da partida de cada candidato (onde está, ou onde descarrega antes) até a coleta, com o número no início.
  // Carga sem coordenada do local: sem anéis nem linhas (os candidatos continuam numerados no mapa).
  function desenharCandidatos(c, r, enquadrarTudo = true) {
    camada.candidatos.clearLayers();
    estado.linhasCand = new Map();
    const coleta = temPonto(c) ? [c.lat, c.lon] : null;
    if (coleta) ANEIS_KM.forEach(([km, rotulo]) => {
      camada.candidatos.addLayer(L.circle(coleta, { radius: km * 1000, className: 'anel-alcance', interactive: false }));
      // o rótulo vai na borda de cima do anel (no centro ficaria em cima da carga)
      camada.candidatos.addLayer(L.marker([c.lat + km / 111.2, c.lon], { interactive: false, keyboard: false,
        icon: L.divIcon({ html: el('span', { class: 'rotulo-anel', text: rotulo }), className: 'icone-livre', iconSize: null }) }));
    });
    const pontos = coleta ? [coleta] : [];
    r.candidatos.slice(0, TOP_CAND).forEach((k, i) => {
      if (!k.partida) return;
      pontos.push(k.partida);
      const v = estado.veiculos.find((x) => x.placa === k.placa);
      const longe = !v || !noMapa(v) || L.latLng(v.lat, v.lon).distanceTo(L.latLng(k.partida)) > 2000;  // vai partir de outro lugar
      if (coleta) {
        const reta = L.polyline([k.partida, coleta], { className: 'linha-candidato', interactive: false });
        estado.linhasCand.set(k.placa, reta);
        // o escolhido já tem o caminho por estrada desenhado: a reta dele fica guardada, fora do mapa
        if (!(estado.trecho && estado.trecho.rota && estado.trecho.placa === k.placa)) camada.candidatos.addLayer(reta);
      }
      if (longe) {
        camada.candidatos.addLayer(L.marker(k.partida, { keyboard: false, icon: L.divIcon({ html: el('div', { class: 'cand-num', text: String(i + 1) }), className: 'icone-livre', iconSize: null }) })
          .bindTooltip(`${k.placa} parte daqui (${k.onde || 'depois da descarga'}) · ${k.km} km · nota ${k.nota}`, { direction: 'top' }));
      }
    });
    if (enquadrarTudo && pontos.length) enquadrar(L.latLngBounds(pontos).pad(0.25), { maxZoom: 11 });
  }

  function limparSelecao() {
    limparTrecho();
    if (controleSug) controleSug.abort();
    estado.sel = null; estado.carga = null; estado.sug = null; estado.rastro = null; estado.rota = null; estado.erroSug = null; estado.lista = null;
    estado.confirmar = null; estado.erroUsar = null; estado.feito = null; estado.procura = null; estado.realcada = null;
    estado.abertaEm = null;
    camada.candidatos.clearLayers(); camada.rastro.clearLayers(); camada.rota.clearLayers();
    desenharColetas(); desenharVeiculos(); painelResumo();
  }

  // Esc / ✕ num veículo aberto a partir da carga (ou de uma lista): volta para ela; senão, para o resumo.
  function voltarUmPasso() {
    if (estado.sel && (estado.carga || estado.lista)) {
      estado.sel = null; estado.rota = null; camada.rota.clearLayers(); camada.rastro.clearLayers(); estado.rastro = null;
      limparTrecho(); desenharVeiculos(); mostrarPainel();
    } else limparSelecao();
  }

  async function mostrarRastro(placa, horas) {
    camada.rastro.clearLayers();
    if (estado.rastro && estado.rastro.placa === placa && estado.rastro.horas === horas) { estado.rastro = null; mostrarPainel(); return; }
    estado.rastro = { placa, horas };
    mostrarPainel();
    try {
      const r = await api(`/api/mapa/rastro/${encodeURIComponent(placa)}?horas=${horas}`);
      if (!r.pontos.length) { avisar(`Sem posições de ${placa} nas últimas ${horas} h.`, true); return; }
      camada.rastro.addLayer(L.polyline(r.pontos, { className: 'linha-rastro' }));
      r.paradas.forEach((p) => camada.rastro.addLayer(L.circleMarker([p.lat, p.lon], { radius: 6, className: 'parada' })
        .bindTooltip(`Parado ${duracaoMin(p.minutos)} · ${quando(p.de)}${p.onde ? ` · ${p.onde}` : ''}`)));
      enquadrar(L.latLngBounds(r.pontos).pad(0.15));
    } catch (erro) { avisar(erro.message, true); }
  }

  // ---- escolher o veículo: "Usar" -> confirmação inline -> grava (POST da tela Veículos) -> próximo passo
  function pedirUsar(placa) {
    if (!podeUsar() || estado.salvando || !(estado.sug && estado.sug.porPlaca.get(placa))) return;
    estado.confirmar = placa; estado.erroUsar = null;
    mostrarPainel();
    const b = lado.querySelector(`[data-confirmar="${CSS.escape(placa)}"]`);
    if (b) { b.focus({ preventScroll: true }); b.scrollIntoView({ block: 'nearest' }); }
  }

  function cancelarConfirmacao() {
    const placa = estado.confirmar;
    estado.confirmar = null; estado.erroUsar = null;
    mostrarPainel();
    const b = placa && lado.querySelector(`[data-pedir-usar="${CSS.escape(placa)}"]`);
    if (b) b.focus({ preventScroll: true });
  }

  // A resposta do POST traz a linha da carga como ficou: a placa e o próximo passo entram já, sem esperar a releitura.
  function aplicarLinha(id, l) {
    const c = estado.coletas.find((x) => x.id === id);
    if (!c || !l) return;
    leituraColetas += 1;  // a leitura que já estava a caminho é de antes desta gravação
    Object.assign(c, { placa: l.veiculo.placa, motorista: l.veiculo.motorista, etapa: l.etapa, situacao: l.situacao, pc: l.pc,
                       acao: l.acao, acao_texto: l.acao_texto, erros: l.erros, avisos: l.avisos, placa_por: null });
  }

  // Segundos desde que a carga foi aberta (relógio do próprio navegador: não depende da hora do PC bater com a do servidor).
  const segundosAberta = (id) => (estado.abertaEm && estado.abertaEm.id === id
    ? Math.round((performance.now() - estado.abertaEm.t) / 1000) : null);

  async function confirmarUsar(placa) {
    const c = cargaAberta();
    const k = estado.sug && estado.sug.porPlaca.get(placa);
    if (!c || !k || c.placa || estado.salvando) return;  // o duplo clique para aqui: o 2º encontra salvando = true
    estado.salvando = true; estado.erroUsar = null;
    mostrarPainel();
    try {
      const r = await api(`/api/carga/${c.id}/veiculo`, { json: { placa, esperada: null, encaixe: {
        origem: 'mapa', posicao: k.posicao, nota: k.nota, primeiras: estado.sug.r.candidatos.slice(0, TOP_CAND).map((x) => x.placa),
        aberta_ha: segundosAberta(c.id) } } });
      estado.confirmar = null;
      estado.usadaAqui = { id: c.id, placa };
      aplicarLinha(c.id, r.linha);
      const problema = r.aviso || r.linha.erros.join(' ');
      avisar(problema ? `${placa} na carga, mas: ${problema}` : `${placa} na carga ${c.cliente || ''} → ${c.destino || ''}.`, Boolean(problema),
        { rotulo: 'Desfazer', ms: 10000, fazer: () => desfazer(c.id, placa) });
      if (estado.carga === c.id && estado.sel) {  // veio do painel do veículo: volta para a carga, que mostra o próximo passo
        estado.sel = null; estado.rota = null; camada.rota.clearLayers(); camada.rastro.clearLayers(); estado.rastro = null;
      }
      desenharColetas(); desenharVeiculos();
      carregarColetas();
    } catch (erro) {
      if (erro.dados && 'placa_atual' in erro.dados) {  // outra pessoa pôs (ou tirou) a placa nesse meio tempo
        estado.confirmar = null;
        avisar(erro.message, true);
        carregarColetas();
      } else if (estado.carga === c.id && estado.confirmar === placa) estado.erroUsar = `Não gravou: ${erro.message}`;
      else avisar(`${placa} não foi gravado na carga ${c.cliente || ''} → ${c.destino || ''}: ${erro.message}`, true);  // a pessoa já saiu dela
    } finally {
      estado.salvando = false;
      mostrarPainel();
      if (estado.erroUsar && estado.confirmar === placa) {
        const b = lado.querySelector(`[data-confirmar="${CSS.escape(placa)}"]`);
        if (b) b.focus({ preventScroll: true });
      }
      else if (estado.carga === c.id) {  // o próximo passo à vista e com o foco (Cadastrar / Gerar PV / Conferir no e-mail)
        const passo = lado.querySelector('.mapa-passo');
        if (passo) passo.scrollIntoView({ block: 'nearest' });
        const b = lado.querySelector('.mapa-passo [data-acao-carga], .mapa-passo .encaixe-estado a');
        if (b) b.focus({ preventScroll: true });
      }
    }
  }

  // "Desfazer" do aviso (10 s): placa vazia tira o veículo da carga, só se ela ainda está com a placa que foi posta aqui.
  async function desfazer(id, placa) {
    try {
      const r = await api(`/api/carga/${id}/veiculo`, { json: { placa: '', esperada: placa } });
      aplicarLinha(id, r.linha);
      if (estado.usadaAqui && estado.usadaAqui.id === id) estado.usadaAqui = null;
      avisar(`${placa} saiu da carga: ela voltou para a fila.`);
    } catch (erro) {
      avisar(`Não desfiz: ${erro.message}`, true);
    }
    desenharColetas(); desenharVeiculos(); mostrarPainel();
    carregarColetas();
  }

  // "Cadastrar PC + PV" / "Gerar PV" (o mesmo do Encaixe, app.js). Simulação: a gaveta mostra o que seria gravado.
  async function executarNoMapa(acao) {
    const c = cargaAberta();
    if (!c || estado.executando) return;
    if (!dados.simulacao) fecharAvisoComAcao();  // gravando a PC/PV com esta placa: desfazer a placa já não cabe
    estado.executando = true;
    mostrarPainel();
    try {
      const r = await executarAcaoCarga(linhaDaColeta(c), acao);
      if (!r.simulacao && r.codigo_pv) {
        estado.feito = { id: c.id, pc: r.codigo, pv: r.codigo_pv, cliente: c.cliente, destino: c.destino, placa: c.placa };
        estado.usadaAqui = null;
      }
      if (!r.simulacao) await carregarColetas();
    } catch (erro) {
      avisar(erro.message, true);
    } finally {
      estado.executando = false;
      mostrarPainel();
    }
  }

  // Linha do candidato no painel <-> o veículo e a linha dele no mapa: passar o mouse (ou o foco) numa acende a outra.
  function realcar(placa, ligar) {
    if (ligar) estado.realcada = placa; else if (estado.realcada === placa) estado.realcada = null;
    const m = marcadores.get(placa);
    const icone = m && m.getElement() && m.getElement().querySelector('.vei-marca, .vei-dot');
    if (icone) icone.classList.toggle('realce', ligar);
    if (m) m.setZIndexOffset(ligar ? 2000 : (placa === estado.sel ? 1000 : 0));
    const reta = estado.linhasCand.get(placa);
    const caminho = reta && reta.getElement && reta.getElement();
    if (caminho) caminho.classList.toggle('realce', ligar);
    const linha = lado.querySelector(`[data-cand-placa="${CSS.escape(placa)}"]`);
    if (linha) linha.classList.toggle('realce', ligar);
  }
  function realcarDoPainel(ev) {
    const li = ev.target.closest ? ev.target.closest('[data-cand-placa]') : null;
    const placa = li ? li.dataset.candPlaca : null;
    if (placa === estado.realcada) return;
    if (estado.realcada) realcar(estado.realcada, false);
    if (placa) realcar(placa, true);
  }
  lado.addEventListener('mouseover', realcarDoPainel);
  lado.addEventListener('focusin', realcarDoPainel);
  lado.addEventListener('mouseleave', () => { if (estado.realcada) realcar(estado.realcada, false); });
  // "Por que essa nota" aberto continua aberto quando o painel é repintado (leitura a cada minuto)
  lado.addEventListener('toggle', (ev) => {
    const d = ev.target;
    if (!d.dataset || !d.dataset.porque) return;
    if (d.open) estado.porqueAbertos.add(d.dataset.porque); else estado.porqueAbertos.delete(d.dataset.porque);
  }, true);

  // ---- modo TV (?tv=1): para ler a 3 m, sem ninguém mexer. Faixa de cima com relógio, hora da leitura (vermelha se
  // velha) e placar grande; o painel roda sozinho entre "Atrasados", "Coletas de hoje sem veículo" e "Sem sinal" (até
  // TV_ITENS por vez). Leitura que falha não apaga nada: a tela fica com os últimos dados e um selo "tentando reconectar".
  const tv = dados.tv ? {
    relogio: document.querySelector('[data-tv-relogio]'), data: document.querySelector('[data-tv-data]'),
    lido: document.querySelector('[data-tv-lido]'), placar: document.querySelector('[data-tv-placar]'),
    velho: document.querySelector('[data-tv-velho]'), pagina: 0, mostrada: null,
  } : null;
  const TV_ITENS = 6;
  const TV_ITENS_COM_FORA = 4;  // com a lista "Fora deste mapa" em cima, a página que gira fica menor
  const TV_FORA_CIDADES = 5;
  const TV_GIRO_MS = 20000;
  const TV_VELHO_MIN = 5;  // a frota é relida a cada minuto (o servidor guarda 2 min): mais que isto, algo travou
  const horaDe = (iso) => (iso ? iso.slice(11, 16) : '');
  const minutosDesde = (iso) => (Date.now() - new Date(iso)) / 60000;

  function placarTV() {
    const naTela = estado.veiculos.filter((v) => noRecorte(v) && noMapa(v));
    if (!estado.lidaEm) { tv.placar.replaceChildren(); return; }
    const semSinal = naTela.filter((v) => v.sem_sinal).length;
    tv.placar.replaceChildren(...STATUS_PLACAR.map(([s, rotulo]) => {
      const n = naTela.filter((v) => v.status === s).length;
      return el('div', { class: `tv-num st-${s}${n ? '' : ' zero'}${s === 'atraso' && n ? ' alerta' : ''}`, 'aria-label': `${n} ${rotulo.toLowerCase()}` },
        el('b', { text: String(n) }), el('span', {}, el('i', { class: `vei-dot st-${s}`, 'aria-hidden': 'true' }), CURTO_STATUS[s]));
    }), el('div', { class: `tv-num tv-num-sinal${semSinal ? '' : ' zero'}`, 'aria-label': `${semSinal} sem sinal` },
      el('b', { text: String(semSinal) }), el('span', {}, amostraSemSinal(), 'Sem sinal')));
  }

  function marcarLidoTV() {
    if (!estado.lidaEm) {
      tv.lido.textContent = estado.erroFrota ? 'Sem dados da frota' : 'Lendo a frota…';
      tv.lido.classList.toggle('velho', Boolean(estado.erroFrota));
    } else {
      const velho = minutosDesde(estado.lidaEm) > TV_VELHO_MIN;
      tv.lido.replaceChildren(...['Frota lida às ', el('b', { text: horaDe(estado.lidaEm) }),
        velho ? el('span', { text: ` · ${tempoRelativo(estado.lidaEm) || 'há muito tempo'}` }) : null].filter(Boolean));
      tv.lido.classList.toggle('velho', velho);
    }
    // a última leitura falhou: os dados ficam, com o selo em cima do mapa
    tv.velho.hidden = !estado.erroFrota;
    tv.velho.textContent = estado.lidaEm ? `Dados de ${horaDe(estado.lidaEm)} — tentando reconectar` : 'Sem conexão com o servidor — tentando reconectar';
  }

  function relogioTV() {
    const agora = new Date();
    tv.relogio.textContent = `${String(agora.getHours()).padStart(2, '0')}:${String(agora.getMinutes()).padStart(2, '0')}`;
    tv.relogio.setAttribute('datetime', agora.toISOString());
    tv.data.textContent = agora.toLocaleDateString('pt-BR', { weekday: 'long', day: '2-digit', month: '2-digit' });
  }

  // Itens de cada página (grandes, sem botão): o essencial para quem olha de longe
  const tvItem = (classe, titulo, ...linhas) => el('li', { class: `tv-item ${classe}` }, titulo, ...linhas.filter(Boolean).map((t) => el('span', { text: t })));
  const itemAtrasado = (v) => tvItem('st-atraso', el('b', { class: 'mono', text: v.placa }),
    v.pv ? `PV ${v.pv.codigo} → ${nomeProprio(v.pv.destino || 'destino sem nome')}` : null,
    [v.pv && v.pv.entrega ? `Entrega era ${quando(v.pv.entrega)}` : null, v.cidade ? `agora em ${nomeProprio(v.cidade)}` : null].filter(Boolean).join(' · '));
  const itemColeta = (c) => tvItem('carga', el('b', { text: `${c.cliente || '—'} → ${c.destino || '—'}` }),
    [c.coleta.hora || 'sem hora', c.local ? `coleta em ${c.local}` : null].filter(Boolean).join(' · '),
    [c.peso, c.pedido, temPonto(c) ? null : 'local sem coordenada'].filter(Boolean).join(' · '));
  const itemSemSinal = (v) => tvItem(`st-${v.status} sem-sinal`, el('b', { class: 'mono', text: v.placa }),
    v.posicao_em ? `Sem sinal ${tempoRelativo(v.posicao_em) || `desde ${quando(v.posicao_em)}`}` : 'Sem sinal: posição sem hora',
    [v.status_texto, v.cidade ? `última posição em ${nomeProprio(v.cidade)}` : null].filter(Boolean).join(' · '));

  function secoesTV() {
    const naTela = estado.veiculos.filter((v) => noRecorte(v) && noMapa(v));
    const porEntrega = (a, b) => ((a.pv && a.pv.entrega) || '9').localeCompare((b.pv && b.pv.entrega) || '9') || ordemPlaca(a, b);
    const porHora = (a, b) => (a.coleta.hora || '99').localeCompare(b.coleta.hora || '99');
    const porSinal = (a, b) => (a.posicao_em || '').localeCompare(b.posicao_em || '') || ordemPlaca(a, b);  // o mais antigo primeiro
    const lendoFrota = estado.lidaEm ? null : (estado.erroFrota ? 'Sem dados da frota ainda: tentando reconectar.' : 'Lendo a frota…');
    let lendoCargas = null;
    if (!estado.coletasEm) lendoCargas = estado.erroColetas ? 'Sem dados das cargas ainda: tentando reconectar.' : 'Lendo as cargas…';
    return [
      { id: 'atraso', titulo: 'Atrasados', itens: naTela.filter((v) => v.status === 'atraso').sort(porEntrega), item: itemAtrasado,
        vazio: lendoFrota || 'Nenhum veículo atrasado agora.' },
      { id: 'hoje', titulo: 'Coletas de hoje sem veículo', itens: estado.coletas.filter((c) => !c.placa && c.dia === 'hoje').sort(porHora),
        item: itemColeta, vazio: lendoCargas || 'Todas as coletas de hoje já têm veículo.',
        nota: estado.erroColetas && estado.coletasEm ? `Lista de ${estado.coletasEm.toTimeString().slice(0, 5)} — tentando reconectar` : null },
      { id: 'sinal', titulo: 'Sem sinal', itens: naTela.filter((v) => v.sem_sinal).sort(porSinal), item: itemSemSinal,
        vazio: lendoFrota || 'Todos os veículos com sinal.' },
    ];
  }

  // Quem está longe do pedaço que a TV mostra (o enquadramento fica na maior parte da frota): por cidade, com as placas
  function blocoForaTV() {
    if (!estado.lidaEm) return null;
    const tela = mapa.getBounds();
    const fora = estado.veiculos.filter((v) => visivel(v) && !tela.contains([v.lat, v.lon]));
    if (!fora.length) return null;
    const porCidade = new Map();
    fora.sort(ordemTV).forEach((v) => {
      const c = cidadeComUf(v.cidade) || 'Cidade não informada';
      if (!porCidade.has(c)) porCidade.set(c, []);
      porCidade.get(c).push(v);
    });
    const cidades = [...porCidade.entries()].sort((a, b) => (b[1].some((v) => v.status === 'atraso') - a[1].some((v) => v.status === 'atraso'))
      || b[1].length - a[1].length || a[0].localeCompare(b[0]));
    const mostradas = cidades.slice(0, TV_FORA_CIDADES);
    const resto = cidades.slice(TV_FORA_CIDADES).reduce((s, [, vs]) => s + vs.length, 0);
    const chip = (v) => el('span', { class: `tv-chip${v.sem_sinal ? ' sem-sinal' : ''}` },
      el('i', { class: `vei-dot st-${v.status}${v.sem_sinal ? ' sem-sinal' : ''}` }), el('span', { text: v.placa }),
      v.status === 'atraso' ? el('b', { class: 'vei-alerta', text: '!' }) : null);
    return el('section', { class: 'tv-fora' },
      el('h2', {}, 'Fora deste mapa ', el('span', { class: 'tv-fora-qtd', text: String(fora.length) })),
      el('ul', { class: 'tv-fora-lista limpa' }, ...mostradas.map(([cidade, vs]) => el('li', {},
        el('span', { class: 'tv-fora-cidade', text: cidade }), el('span', { class: 'tv-fora-placas' }, ...vs.map(chip))))),
      resto ? el('p', { class: 'tv-fora-resto', text: `+ ${resto} ${resto === 1 ? 'veículo' : 'veículos'} em outras cidades` }) : null);
  }

  function painelTV() {
    if (!tv) return;
    placarTV();
    const secoes = secoesTV();
    const fora = blocoForaTV();
    const porPagina = fora ? TV_ITENS_COM_FORA : TV_ITENS;
    // cada seção vira uma ou mais páginas de até porPagina; seção vazia tem a sua página (a boa notícia também conta)
    const paginas = secoes.flatMap((s) => {
      const partes = Math.max(1, Math.ceil(s.itens.length / porPagina));
      return Array.from({ length: partes }, (_, i) => ({ ...s, parte: i + 1, partes, pedaco: s.itens.slice(i * porPagina, (i + 1) * porPagina) }));
    });
    const p = paginas[tv.pagina % paginas.length];
    const chave = `${p.id}:${p.parte}`;
    const nova = chave !== tv.mostrada;  // a leitura de cada minuto repinta a mesma página sem a animação de troca
    tv.mostrada = chave;
    pintar('tv', fora,
      el('ol', { class: 'tv-abas' }, ...secoes.map((s) => el('li', { class: `tv-aba tv-aba-${s.id}${s.id === p.id ? ' ativa' : ''}${s.itens.length ? ' tem' : ''}` },
        el('b', { text: String(s.itens.length) }), el('span', { text: s.titulo })))),
      el('section', { class: `tv-pagina tv-pagina-${p.id}${nova ? ' entra' : ''}` },
        el('h2', {}, p.titulo, p.partes > 1 ? el('span', { class: 'sutil', text: ` · ${p.parte} de ${p.partes}` }) : null),
        p.nota ? el('p', { class: 'tv-nota', text: p.nota }) : null,
        p.pedaco.length ? el('ul', { class: 'tv-lista limpa' }, ...p.pedaco.map(p.item)) : el('p', { class: 'tv-vazio', text: p.vazio })),
      el('div', { class: 'tv-pontos', 'aria-hidden': 'true' }, ...paginas.map((x, i) => el('i', { class: i === tv.pagina % paginas.length ? 'ativo' : null }))));
  }

  // Recarrega a página 1x por dia de madrugada (memória do navegador da TV, versão nova do sistema). Só se o servidor
  // responder: com ele fora, trocar a tela com dados por uma página de erro deixaria a TV sem nada até alguém mexer.
  function agendarRecargaTV() {
    const agora = new Date();
    // passou das 04:00 (inclusive a página que acabou de recarregar às 04:05): só amanhã. Comparar com o minuto sorteado
    // recarregaria de novo dentro da janela (04:05 -> sorteia 04:15 -> recarrega -> sorteia 04:18...)
    const alvo = new Date(agora.getFullYear(), agora.getMonth(), agora.getDate(), 4, 0);
    if (alvo <= agora) alvo.setDate(alvo.getDate() + 1);
    alvo.setMinutes(Math.floor(Math.random() * 20));
    setTimeout(recarregarTV, alvo - agora);
  }
  async function recarregarTV() {
    try {
      const r = await fetch('/saude', { cache: 'no-store' });
      if (r.ok) { location.reload(); return; }
    } catch (_) { /* servidor fora: tenta daqui a pouco */ }
    setTimeout(recarregarTV, 5 * 60000);
  }

  function iniciarTV() {
    relogioTV();
    setInterval(relogioTV, 1000);
    setInterval(() => { tv.pagina += 1; painelTV(); }, TV_GIRO_MS);
    // cursor some depois de 5 s parado (volta ao mexer o mouse)
    let parado;
    const mexeu = () => {
      document.body.classList.remove('tv-sem-cursor');
      clearTimeout(parado);
      parado = setTimeout(() => document.body.classList.add('tv-sem-cursor'), 5000);
    };
    document.addEventListener('mousemove', mexeu, { passive: true });
    mexeu();
    agendarRecargaTV();
    painelTV();
    marcarLidoTV();
  }

  // ---- leituras
  // Bases refeitas a cada leitura (base nova aparece sem recarregar a página); a escolhida continua escolhida.
  function montarBases() {
    if (!selBase) return;
    const atual = selBase.value;
    const bases = new Set(estado.veiculos.map((v) => v.base).filter(Boolean));
    if (atual) bases.add(atual);
    const chave = [...bases].sort().join('|');
    if (chave === montarBases.chave) return;  // mesma lista: não mexe (fecharia o select aberto)
    montarBases.chave = chave;
    selBase.replaceChildren(el('option', { value: '', text: 'Todas as bases' }),
      ...[...bases].sort().map((b) => el('option', { value: b, text: nomeProprio(b) })));
    selBase.value = atual;
  }

  async function carregarFrota() {
    try {
      const r = await api(`/api/mapa/frota${dados.tv ? '?tv=1' : ''}`);
      const nova = r.lida_em !== estado.lidaEm;
      estado.veiculos = r.veiculos.filter((v) => !pickups.has(Number(v.cod_frota)))
        .map((v) => (v.bloqueios ? v : { ...v, bloqueios: [], avisos: [] }));  // a TV não recebe bloqueios nem avisos
      estado.lidaEm = r.lida_em;
      estado.erroFrota = null;
      montarBases();
      desenharVeiculos();
      if (estado.primeira) {
        estado.primeira = false;
        verNucleo();  // começa onde está a maior parte da frota (a seleção do enderecoço, se houver, enquadra depois)
        aplicarEndereco();
      } else if (nova && estado.carga && estado.sug && podeUsar() && !estado.confirmar && !estado.salvando) {
        // só depois do 1º ranking (não aborta o que está chegando) e fora da confirmação (a lista não muda sob o clique)
        buscarSugestoes(estado.carga, true);  // a frota mudou: o ranking da carga aberta também
      }
      // listas (fila, grupo, sem posição) repintam sempre: pintar() mantém rolagem, foco e grupos abertos
      if (emLista() || podeRepintar()) mostrarPainel();
      marcarLido();
      anunciarFrota();
    } catch (erro) {
      const hora = estado.lidaEm ? ` (mostrando a leitura das ${estado.lidaEm.slice(11, 16)})` : '';
      estado.erroFrota = `Não consegui ler a frota: ${erro.message}${hora}`;
      if (dados.tv) {  // a TV fica com os últimos dados, avisa no selo e tenta de novo antes do minuto
        marcarLido();
        painelTV();
        if (!estado.tvRetentar) estado.tvRetentar = setTimeout(() => { estado.tvRetentar = null; carregarFrota(); }, 20000);
        return;
      }
      if (lido) lido.textContent = estado.erroFrota;
      anunciarFrota();
      if (estado.primeira) {
        pintar('erro', el('div', { class: 'mapa-topo' }, el('h2', { text: dados.tv ? 'Frota agora' : 'Frota' })),
          el('p', { class: 'chip vermelho', text: estado.erroFrota }),
          el('button', { type: 'button', class: 'botao primario peq', 'data-tentar': true, text: 'Tentar de novo' }),
          el('p', { class: 'sutil', text: 'A tela tenta de novo sozinha a cada minuto.' }));
      } else if (!estado.sel && !estado.carga && !estado.lista) painelResumo();
    }
  }

  // Cada leitura das coletas tem um número; a resposta de uma leitura que começou antes de outra (ou antes de a tela
  // gravar uma placa, aplicarLinha) é descartada: não traz de volta a carga sem placa.
  let leituraColetas = 0;
  async function carregarColetas() {
    const minha = ++leituraColetas;
    // a carga aberta (ou a do link #carga-N, ou as de um e-mail #cargas-1,2) vem mesmo que os e-mails sejam de antes do
    // período (o e-mail achado na busca da fila pode ser de qualquer data)
    const h = lerHash();
    const pedidas = estado.carga ? [estado.carga]
      : (estado.lista && estado.lista.tipo === 'cargas' ? estado.lista.ids : (h.carga ? [h.carga] : h.cargas || []));
    try {
      // TV: ?tv=1 (o servidor manda só o que vai para a parede; na sessão de TV ele ignora o período e o ?carga=)
      const r = await api(`/api/mapa/coletas?${dados.consulta}${pedidas.length && !dados.tv ? `&carga=${pedidas.join(',')}` : ''}${dados.tv ? '&tv=1' : ''}`);
      if (minha !== leituraColetas) return;
      estado.coletas = r.coletas.map((c) => ({ ...c, dia: diaDaColeta(c.coleta.data) }));
      estado.semLocal = r.sem_local;
      estado.jaNoErp = r.ja_no_erp || 0;
      estado.periodoEmails = { de: r.de, ate: r.ate };
      estado.coletasEm = new Date();
      estado.erroColetas = null;
      desenharColetas();
      // fila "Para programar" sempre em dia; carga aberta que recebeu placa em outra tela, ou saiu da lista: o painel
      // conta, em vez de seguir oferecendo "Usar". Antes da 1ª leitura da frota o painel espera (não mostra "0 veículos").
      if (estado.confirmar && !podeUsar() && !estado.salvando) { estado.confirmar = null; estado.erroUsar = null; }
      if (dados.tv) { painelTV(); return; }
      if (estado.primeira) return;
      if (emLista() || (estado.carga && podeRepintar())) mostrarPainel();
    } catch (erro) {
      if (minha !== leituraColetas) return;
      if (dados.tv) { estado.erroColetas = erro.message; painelTV(); return; }  // a TV mantém a lista e avisa nela
      avisar(`Cargas sem veículo: ${erro.message}`, true);
    }
  }

  // Leitor de tela: uma frase curta numa região de status (não o painel inteiro), só quando muda algo que importa
  // (1ª leitura, quantos atrasados, erro e volta da leitura). O painel em si não é "ao vivo".
  const anuncio = document.querySelector('[data-mapa-anuncio]');
  function anunciarFrota() {
    if (!anuncio) return;
    if (estado.erroFrota) {
      if (estado.anunciado !== 'erro') anuncio.textContent = 'Não consegui ler a frota. A tela tenta de novo sozinha.';
      estado.anunciado = 'erro';
      return;
    }
    const naTela = estado.veiculos.filter((v) => noRecorte(v) && noMapa(v));
    const atrasados = naTela.filter((v) => v.status === 'atraso').length;
    const chave = `ok:${atrasados}`;
    if (estado.anunciado === chave) return;
    const primeira = !estado.anunciado;
    estado.anunciado = chave;
    const quantos = atrasados ? `${atrasados} ${atrasados === 1 ? 'atrasado' : 'atrasados'}` : 'nenhum atrasado';
    anuncio.textContent = `Frota atualizada às ${estado.lidaEm.slice(11, 16)}: ${primeira ? `${naTela.length} veículos no mapa, ` : ''}${quantos}.`;
  }

  function marcarLido() {
    if (dados.tv) { marcarLidoTV(); return; }
    if (!lido || !estado.lidaEm) return;
    lido.textContent = `Frota lida ${tempoRelativo(estado.lidaEm) || `às ${estado.lidaEm.slice(11, 16)}`}`;
  }

  function verTudo() {
    const pontos = estado.veiculos.filter(visivel).map((v) => [v.lat, v.lon]);
    if (pontos.length) enquadrar(L.latLngBounds(pontos).pad(0.1));
  }

  // Onde está a maior parte da frota: os 70% mais perto do ponto mediano (no mínimo 40 km em volta). Um caminhão em Mato
  // Grosso não pode afastar o mapa de todo mundo que está em Campinas e São Paulo; quem fica de fora aparece no aviso
  // "N veículos fora da tela", com o botão para ver todos.
  function limitesDoNucleo(vs) {
    if (!vs.length) return null;
    const mediana = (lista) => { const s = lista.slice().sort((a, b) => a - b); return s[s.length >> 1]; };
    const meio = L.latLng(mediana(vs.map((v) => v.lat)), mediana(vs.map((v) => v.lon)));
    const dist = vs.map((v) => ({ v, d: meio.distanceTo([v.lat, v.lon]) })).sort((a, b) => a.d - b.d);
    const corte = Math.max(40000, dist[Math.min(dist.length - 1, Math.floor(dist.length * 0.7))].d);
    return L.latLngBounds(dist.filter((x) => x.d <= corte).map((x) => [x.v.lat, x.v.lon])).pad(0.12);
  }
  function verNucleo() {
    const limites = limitesDoNucleo(estado.veiculos.filter(visivel));
    // TV: folga nas bordas para os cartões das placas caberem em volta dos veículos da beirada
    if (limites) enquadrar(limites, dados.tv ? { maxZoom: ZOOM_MAX_NUCLEO, padding: [30, 30] } : { maxZoom: ZOOM_MAX_NUCLEO });
  }

  // Aviso no canto do mapa: quantos veículos (dos filtros de agora) estão fora da parte que aparece na tela.
  let caixaFora = null;
  const avisoFora = L.control({ position: 'topright' });
  avisoFora.onAdd = () => {
    caixaFora = el('div', { class: 'mapa-fora', hidden: true });
    L.DomEvent.disableClickPropagation(caixaFora);
    caixaFora.addEventListener('click', (ev) => { if (ev.target.closest('[data-ver-todos-fora]')) verTudo(); });
    return caixaFora;
  };
  if (!dados.tv) avisoFora.addTo(mapa);  // a TV lista quem ficou fora na coluna ("Fora deste mapa")
  function mostrarFora() {
    if (!caixaFora) return;
    const tela = mapa.getBounds();
    const fora = estado.veiculos.filter((v) => visivel(v) && !tela.contains([v.lat, v.lon])).length;
    caixaFora.hidden = !fora;
    if (fora) {
      caixaFora.replaceChildren(el('span', { text: `${fora} ${fora === 1 ? 'veículo fora' : 'veículos fora'} da tela` }),
        dados.tv ? null : el('button', { type: 'button', class: 'link', 'data-ver-todos-fora': true, text: 'Ver todos' }));
    }
  }
  mapa.on('moveend', mostrarFora);

  // ---- enderecoço da tela. Filtros na query (?base= &terceiros=1 &status= &coleta= &q=), gravados com replaceState: não
  // criam passos no Voltar. O que está aberto vai no hash (#carga-N, #placa-X, #carga-N&placa-X = veículo aberto a partir
  // da carga, #cargas-1,2 = cargas de um e-mail), com pushState: o Voltar do navegador desfaz a escolha. O resto da query
  // (?dias=, ?de=&ate=, ?tv=1) fica como veio. Aplicar o enderecoço (popstate) grava com replaceState e só quando o hash
  // calculado opcao_12 do atual: não há laço escolher -> push -> popstate -> escolher.
  function urlDoEstado(hash) {
    const url = new URL(location.href);
    const por = (k, v) => (v ? url.searchParams.set(k, v) : url.searchParams.delete(k));
    por('base', baseEscolhida());
    por('terceiros', chkTerceiros && chkTerceiros.checked ? '1' : '');
    por('status', estado.filtro);
    por('coleta', estado.periodo !== PERIODO_PADRAO ? estado.periodo : '');
    por('q', estado.termo);
    url.hash = hash;
    return url;
  }
  function hashDaSelecao() {
    if (estado.carga) return `#carga-${estado.carga}${estado.sel ? `&placa-${encodeURIComponent(estado.sel)}` : ''}`;
    if (estado.sel) return `#placa-${encodeURIComponent(estado.sel)}`;
    if (estado.lista && estado.lista.tipo === 'cargas') return `#cargas-${estado.lista.ids.join(',')}`;
    return '';
  }
  function gravarFiltros() {
    if (dados.tv) return;
    try { history.replaceState(history.state, '', urlDoEstado(location.hash)); } catch (_) { /* fica só na tela */ }
  }
  function gravarSelecao() {
    if (dados.tv || estado.primeira) return;  // antes da 1ª leitura o hash é o do link, ainda não aberto
    const hash = hashDaSelecao();
    if (semPorcento(hash) === semPorcento(location.hash)) return;
    try {
      if (semHistorico) history.replaceState(history.state, '', urlDoEstado(hash));
      else history.pushState(null, '', urlDoEstado(hash));
    } catch (_) { /* fica só na tela */ }
  }
  function lerHash() {
    const alvo = { carga: null, placa: null, cargas: null };
    location.hash.replace(/^#/, '').split('&').forEach((parte) => {
      let m = parte.match(/^carga-(\d+)$/);
      if (m) { alvo.carga = Number(m[1]); return; }
      m = semPorcento(parte).match(/^placa-([A-Za-z0-9]+)$/);
      if (m) { alvo.placa = m[1].toUpperCase(); return; }
      m = parte.match(/^cargas-(\d+(?:,\d+)*)$/);
      if (m) alvo.cargas = m[1].split(',').map(Number).slice(0, 60);
    });
    return alvo;
  }
  // A placa do link pode ser a da carreta: abre o cavalo que a puxa.
  const placaDaFrota = (p) => (estado.veiculos.some((v) => v.placa === p) ? p
    : (estado.veiculos.find((v) => v.placa_carreta === p) || {}).placa || p);

  // Abre o que o enderecoço pede (1ª leitura da frota, Voltar/Avançar do navegador, hash editado à mão).
  function aplicarEndereco() {
    if (estado.primeira || dados.tv) return;  // a 1ª leitura da frota chama de novo; a TV não abre nada pelo enderecoço
    const a = lerHash();
    const placa = a.placa ? placaDaFrota(a.placa) : null;
    semPush(() => {
      if (a.carga) {
        if (estado.carga !== a.carga) selecionarCarga(a.carga);  // síncrono até pedir o ranking: já pinta a carga
        if (placa && estado.sel !== placa) selecionarVeiculo(placa, true);
        else if (!placa && estado.sel) voltarUmPasso();
      } else if (placa) {
        if (estado.carga || estado.lista) limparSelecao();
        if (estado.sel !== placa) selecionarVeiculo(placa, true);
      } else if (a.cargas) {
        const igual = estado.lista && estado.lista.tipo === 'cargas' && estado.lista.ids.join() === a.cargas.join();
        if (!igual || estado.sel || estado.carga) abrirCargas(a.cargas);
      } else if (estado.sel || estado.carga || (estado.lista && estado.lista.tipo === 'cargas')) limparSelecao();
      // hash que não abre nada (#foo, #cargas-1,x) ou que muda (carreta -> cavalo): acerta o enderecoço sem criar um passo
      // a mais no Voltar (sem isto, a repintura seguinte faria pushState e o Voltar cairia de novo no hash inválido)
      gravarSelecao();
    });
  }

  function abrirCargas(ids) {
    limparSelecao();
    estado.lista = { tipo: 'cargas', ids };
    mostrarPainel();
    const pontos = estado.coletas.filter((c) => ids.includes(c.id) && temPonto(c)).map((c) => [c.lat, c.lon]);
    if (pontos.length) enquadrar(L.latLngBounds(pontos).pad(0.3), { maxZoom: 11 });
  }

  // Período da fila (data da coleta): só no navegador (a leitura do servidor já traz todas as cargas sem veículo dos
  // e-mails do período ?dias=); fica na URL para recarregar igual.
  function escolherPeriodo(p) {
    if (!PERIODOS_COLETA.some(([x]) => x === p)) return;
    estado.periodo = p;
    filtrosMudaram();
    desenharColetas();
    mostrarPainel();
  }

  // ---- eventos
  mapa.on('zoomend', () => { desenharVeiculos(); desenharColetas(); });
  document.addEventListener('click', (ev) => {
    const alvo = ev.target.closest('[data-status], [data-tirar], [data-limpar-filtros], [data-copiar-link], [data-placa], [data-carga], [data-fechar], [data-rastro], '
      + '[data-copiar-placa], [data-ver-tudo], [data-sem-posicao], [data-atencao-toda], [data-mostrar-terceiros], [data-tentar], [data-recolher], [data-periodo], '
      + '[data-ver-periodo], [data-rastro-placa], [data-pedir-usar], [data-confirmar], [data-cancelar], [data-acao-carga], [data-procurar]');
    if (!alvo || alvo.disabled) return;
    if (alvo.dataset.tirar) tirarFiltro(alvo.dataset.tirar);
    else if (alvo.hasAttribute('data-limpar-filtros')) limparFiltros();
    else if (alvo.hasAttribute('data-copiar-link')) {
      copiarTexto(urlDoEstado(hashDaSelecao()).href).then((ok) => avisar(ok ? 'Link copiado: quem abrir vê esta mesma tela.' : 'Não consegui copiar o link.', !ok));
    } else if (alvo.dataset.pedirUsar) pedirUsar(alvo.dataset.pedirUsar);
    else if (alvo.dataset.confirmar) confirmarUsar(alvo.dataset.confirmar);
    else if (alvo.hasAttribute('data-cancelar')) cancelarConfirmacao();
    else if (alvo.dataset.acaoCarga) executarNoMapa(alvo.dataset.acaoCarga);
    else if (alvo.dataset.procurar) procurarCargas(alvo.dataset.procurar);
    else if (alvo.hasAttribute('data-recolher')) alternarRecolhido(alvo);
    else if (alvo.dataset.periodo || alvo.dataset.verPeriodo) escolherPeriodo(alvo.dataset.periodo || alvo.dataset.verPeriodo);
    else if (alvo.dataset.rastroPlaca) {  // "Ver rastro 6 h" de "Pedem atenção": abre o veículo e enquadra o rastro
      selecionarVeiculo(alvo.dataset.rastroPlaca, false, false);
      mostrarRastro(alvo.dataset.rastroPlaca, 6);
    } else if (alvo.hasAttribute('data-sem-posicao')) { estado.lista = 'semposicao'; painelSemPosicao(); }
    else if (alvo.hasAttribute('data-atencao-toda')) { estado.atencaoToda = !estado.atencaoToda; painelResumo(); }
    else if (alvo.hasAttribute('data-mostrar-terceiros')) {
      if (chkTerceiros) { chkTerceiros.checked = true; chkTerceiros.dispatchEvent(new Event('change')); }
    } else if (alvo.hasAttribute('data-tentar')) { pintar('lendo', el('p', { class: 'sutil', text: 'Lendo a frota…' })); carregarFrota(); }
    else if (alvo.dataset.status) escolherFiltro(alvo.dataset.status);
    else if (alvo.dataset.placa) selecionarVeiculo(alvo.dataset.placa, true);
    else if (alvo.dataset.carga) selecionarCarga(Number(alvo.dataset.carga));
    else if (alvo.hasAttribute('data-fechar')) voltarUmPasso();  // volta um passo: para a carga ou a lista de onde veio
    else if (alvo.dataset.rastro) mostrarRastro(estado.sel, Number(alvo.dataset.rastro));
    else if (alvo.dataset.copiarPlaca) copiarTexto(alvo.dataset.copiarPlaca).then((ok) => avisar(ok ? 'Placa copiada.' : 'Não consegui copiar.', !ok));
    else if (alvo.hasAttribute('data-ver-tudo')) verNucleo();
  });
  // ---- busca universal: acha veículo (placa, carreta, frota, motorista), carga sem PV (cliente, local de coleta, destino,
  // cidade, pedido, PC, referência) e PV aberta (número, destino, local de coleta) e abre o escolhido. Digitar NÃO filtra o
  // mapa (procurar um cliente apagaria a frota e os candidatos da carga aberta); "Filtrar o mapa por …" vira o filtro de
  // texto, com chip na barra, no placar e na URL (?q=). Menu: combobox + listbox agrupado (setas, Enter, Esc, clique).
  const caixaBusca = document.querySelector('[data-busca-caixa]');
  const listaBusca = document.getElementById('mapa-busca-lista');
  const resumoBusca = document.querySelector('[data-busca-resumo]');
  let opcoesBusca = [];
  let ativaBusca = -1;
  let textoDaLista = null;  // texto de que o menu aberto mostra os resultados (o Enter não escolhe de um texto anterior)

  function procurar(texto) {
    const termos = separar(texto);
    const comeco = texto.toUpperCase().replace(/[^A-Z0-9]/g, '');
    const veiculos = estado.veiculos.filter((v) => casa(semAcentoMapa([v.placa, v.placa_carreta, v.frota, v.motorista].join(' ')), termos))
      .sort((a, b) => (b.placa.startsWith(comeco) - a.placa.startsWith(comeco)) || ordemPlaca(a, b));
    const cargas = estado.coletas.filter((c) => casa(semAcentoMapa([c.cliente, c.local, c.destino, c.cidade, c.pedido, c.pc, c.ref].join(' ')), termos))
      .sort((a, b) => (Boolean(a.placa) - Boolean(b.placa)) || (urgencia(a.dia) - urgencia(b.dia))
        || `${a.coleta.data || '9'}${a.coleta.hora || ''}`.localeCompare(`${b.coleta.data || '9'}${b.coleta.hora || ''}`));
    const pvs = [];
    estado.veiculos.forEach((v) => pvsDoVeiculo(v).forEach((p) => {
      if (casa(semAcentoMapa([p.codigo, p.destino, p.coleta_nome].join(' ')), termos)) pvs.push({ p, v, atual: p === v.pv });
    }));
    pvs.sort((a, b) => (String(b.p.codigo).startsWith(comeco) - String(a.p.codigo).startsWith(comeco))
      || String(a.p.codigo).localeCompare(String(b.p.codigo)));
    // "Filtrar o mapa": quantos o mapa mostraria com este texto e os outros filtros de agora (e quantos ficam de fora)
    const comTexto = estado.veiculos.filter((v) => casa(textoDoVeiculo(v), termos));
    const noMapaComTexto = comTexto.filter((v) => noMapa(v) && noRecorteCom(v, termos) && (!estado.filtro || noFiltro(v, estado.filtro))).length;
    return { veiculos, cargas, pvs, comTexto: comTexto.length, noMapaComTexto };
  }

  function mostrarBusca() {
    if (!busca || !caixaBusca) return;
    const texto = busca.value.trim().slice(0, 60);
    if (!texto) { fecharBusca(); return; }
    textoDaLista = texto;
    const r = procurar(texto);
    opcoesBusca = [];
    // as opções são criadas na ordem em que aparecem (o índice é o das setas)
    const opcao = (o, ...filhos) => {
      const i = opcoesBusca.push(o) - 1;
      return el('div', { role: 'option', id: `mapa-busca-op-${i}`, class: 'mbl-op', 'data-i': i, 'aria-selected': 'false' }, ...filhos);
    };
    const grupo = (id, titulo, total, itens) => (itens.length ? el('div', { role: 'group', class: 'mbl-grupo', 'aria-labelledby': `mapa-busca-g-${id}` },
      el('div', { class: 'mbl-titulo', id: `mapa-busca-g-${id}` }, el('span', { text: titulo }),
        el('span', { class: 'sutil', text: total > LIMITE_BUSCA ? `${LIMITE_BUSCA} de ${total}: digite mais para afinar`
          : (total ? String(total) : 'nenhum pela placa ou motorista') })),
      ...itens) : null);
    const vei = r.veiculos.slice(0, LIMITE_BUSCA).map((v) => opcao({ tipo: 'veiculo', placa: v.placa },
      el('i', { class: `vei-dot st-${v.status}${v.sem_sinal ? ' sem-sinal' : ''}`, 'aria-hidden': 'true' }),
      el('span', { class: 'mbl-texto' },
        el('span', {}, el('b', { class: 'mono', text: v.placa }), ` ${[v.placa_carreta ? `+ ${v.placa_carreta}` : null, v.motorista ? nomeProprio(v.motorista) : 'sem motorista fixo'].filter(Boolean).join(' · ')}`),
        el('span', { class: 'sutil', text: [v.status_texto, v.frota, v.base ? `base ${nomeProprio(v.base)}` : null, v.terceiro ? 'terceiro' : null,
          !noMapa(v) ? 'sem posição' : (!visivel(v) ? 'escondido pelos filtros' : null)].filter(Boolean).join(' · ') }))));
    if (r.comTexto > 1) {
      vei.push(opcao({ tipo: 'filtrar', texto },
        el('i', { class: 'mbl-ico', 'aria-hidden': 'true' }),
        el('span', { class: 'mbl-texto' }, el('b', { text: `Filtrar o mapa por “${texto}”` }),
          el('span', { class: 'sutil', text: `${r.noMapaComTexto} ${r.noMapaComTexto === 1 ? 'veículo fica' : 'veículos ficam'} no mapa`
            + `${r.comTexto > r.noMapaComTexto ? ` (${r.comTexto - r.noMapaComTexto} sem posição ou fora dos outros filtros)` : ''}; o placar conta só eles` }))));
    }
    const car = r.cargas.slice(0, LIMITE_BUSCA).map((c) => opcao({ tipo: 'carga', id: c.id },
      el('i', { class: `coleta-marca mini dia-${c.dia}`, 'aria-hidden': 'true' }),
      el('span', { class: 'mbl-texto' }, el('b', { text: `${c.cliente || '—'} → ${c.destino || '—'}` }),
        el('span', { class: 'sutil', text: [c.dia === 'semdata' ? 'sem data' : `${c.dia === 'atrasada' ? 'vencida: ' : ''}${c.coleta.texto}`,
          c.local ? `coleta em ${c.local}` : null, c.pedido, c.pc ? `PC ${c.pc}` : null, c.placa ? `já com ${c.placa}` : 'sem veículo'].filter(Boolean).join(' · ') }))));
    const pv = r.pvs.slice(0, LIMITE_BUSCA).map(({ p, v, atual }) => opcao({ tipo: 'pv', placa: v.placa },
      el('i', { class: `vei-dot st-${v.status}`, 'aria-hidden': 'true' }),
      el('span', { class: 'mbl-texto' }, el('b', { text: `PV ${p.codigo} → ${p.destino || 'destino sem nome'}` }),
        el('span', { class: 'sutil', text: [`${v.placa}${v.motorista ? ` (${nomeProprio(v.motorista)})` : ''}`, atual ? 'PV atual' : 'próxima PV',
          p.coleta ? `coleta ${quando(p.coleta)}` : null].filter(Boolean).join(' · ') }))));
    listaBusca.replaceChildren(...[grupo('vei', 'Veículos', r.veiculos.length, vei), grupo('car', 'Cargas', r.cargas.length, car),
      grupo('pv', 'PVs abertas', r.pvs.length, pv)].filter(Boolean));
    const total = r.veiculos.length + r.cargas.length + r.pvs.length;
    if (total) {
      resumoBusca.textContent = `Veículos ${r.veiculos.length} · Cargas ${r.cargas.length} · PVs ${r.pvs.length}. Enter abre o primeiro.`;
    } else {
      const pe = estado.periodoEmails;
      resumoBusca.replaceChildren(el('b', { text: `Nada encontrado para “${texto}”` }),
        el('span', { class: 'sutil', text: 'Procura placa, carreta, frota e motorista; cliente, local de coleta, destino, pedido e PC das cargas sem PV'
          + `${pe ? ` (e-mails de ${diaMesIso(pe.de)} a ${diaMesIso(pe.ate)})` : ''}; número e destino das PVs abertas.` }));
    }
    caixaBusca.hidden = false;
    busca.setAttribute('aria-expanded', 'true');
    // Enter abre o primeiro resultado (veículo, carga ou PV); "Filtrar o mapa" só com as setas ou o clique
    const primeiro = opcoesBusca.findIndex((o) => o.tipo !== 'filtrar');
    ativarBusca(primeiro >= 0 ? primeiro : (opcoesBusca.length ? 0 : -1));
  }

  function ativarBusca(i) {
    ativaBusca = i;
    listaBusca.querySelectorAll('[role="option"]').forEach((o) => {
      const sim = Number(o.dataset.i) === i;
      o.classList.toggle('ativa', sim);
      o.setAttribute('aria-selected', String(sim));
      if (sim) o.scrollIntoView({ block: 'nearest' });
    });
    if (i >= 0) busca.setAttribute('aria-activedescendant', `mapa-busca-op-${i}`); else busca.removeAttribute('aria-activedescendant');
  }

  function fecharBusca() {
    if (!caixaBusca) return;
    caixaBusca.hidden = true;
    busca.setAttribute('aria-expanded', 'false');
    busca.removeAttribute('aria-activedescendant');
    ativaBusca = -1;
  }

  // Escolheu: abre e manda o foco para o painel (as setas, 1-8 e o Esc do painel passam a valer)
  function escolherNaBusca(i) {
    const o = opcoesBusca[i];
    if (!o) return;
    fecharBusca();
    busca.value = '';
    if (o.tipo === 'filtrar') {
      estado.termo = o.texto;
      redesenharRecorte();
      verTudo();
      avisar(`Mapa filtrado por “${o.texto}”. O ✕ no chip da barra tira o filtro.`);
      return;
    }
    focarPainel();
    if (o.tipo === 'carga') selecionarCarga(o.id);
    else selecionarVeiculo(o.placa, true);
  }

  if (busca && caixaBusca) {
    let espera;
    busca.addEventListener('input', () => { clearTimeout(espera); espera = setTimeout(mostrarBusca, 120); });
    busca.addEventListener('focus', () => { if (busca.value.trim()) mostrarBusca(); });
    busca.addEventListener('blur', () => setTimeout(() => { if (document.activeElement !== busca) fecharBusca(); }, 120));
    caixaBusca.addEventListener('mousedown', (ev) => ev.preventDefault());  // clicar no menu não tira o foco da busca
    caixaBusca.addEventListener('click', (ev) => {
      const op = ev.target.closest('[role="option"]');
      if (op) escolherNaBusca(Number(op.dataset.i));
    });
    busca.addEventListener('keydown', (ev) => {
      const aberta = !caixaBusca.hidden;
      if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
        ev.preventDefault();
        if (!aberta) { mostrarBusca(); return; }
        const n = opcoesBusca.length;
        if (n) ativarBusca((ativaBusca + (ev.key === 'ArrowDown' ? 1 : -1) + n) % n);
      } else if (ev.key === 'Enter') {
        ev.preventDefault();
        clearTimeout(espera);
        if (!busca.value.trim()) return;
        // Enter logo depois de digitar (antes da espera de 120 ms): o menu ainda é do texto anterior, refaz
        if (!aberta || textoDaLista !== busca.value.trim().slice(0, 60)) mostrarBusca();
        if (opcoesBusca.length) escolherNaBusca(Math.max(0, ativaBusca));
      } else if (ev.key === 'Escape') {
        if (aberta) { ev.preventDefault(); fecharBusca(); } else if (busca.value) { ev.preventDefault(); busca.value = ''; }
      }
    });
  }
  // painéis de lista (fila, grupo do mapa, sem posição): nada escolhido
  function emLista() { return !estado.sel && !estado.carga; }
  // base, texto filtrado e terceiros mudam o que o placar conta: redesenha o mapa e o resumo juntos (e o painel aberto,
  // que avisa se os filtros escondem o veículo)
  function redesenharRecorte() {
    desenharVeiculos();
    filtrosMudaram();
    if (emLista() || podeRepintar()) mostrarPainel();
  }
  // escolher a base leva o mapa até onde estão os veículos dela (sem tirar o foco de um veículo ou carga aberta)
  if (selBase) selBase.addEventListener('change', () => { redesenharRecorte(); if (!estado.sel && !estado.carga) verNucleo(); });
  if (chkTerceiros) chkTerceiros.addEventListener('change', async () => {
    filtrosMudaram();
    desenharVeiculos();
    if (!estado.carga) { mostrarPainel(); return; }
    const sel = estado.sel;  // refaz o ranking e volta ao veículo que estava aberto (sem criar passos no Voltar)
    await semPush(() => selecionarCarga(estado.carga));
    if (sel) semPush(() => selecionarVeiculo(sel));
  });
  window.addEventListener('popstate', aplicarEndereco);
  window.addEventListener('hashchange', aplicarEndereco);  // hash editado à mão (o popstate também vem; aplicar é idempotente)
  const camadaCheck = (id, fn) => { const c = document.getElementById(id); if (c) c.addEventListener('change', () => fn(c.checked)); };
  camadaCheck('cam-coletas', () => desenharColetas());
  camadaCheck('cam-vencidas', () => { desenharColetas(); if (!estado.sel && !estado.carga) painelResumo(); });
  camadaCheck('cam-destinos', () => desenharVeiculos());
  camadaCheck('cam-cercas', ligarCercas);
  // Teclado (mesma convenção do Encaixe): ↑/↓ percorrem os candidatos da carga aberta (no painel do veículo, trocam de
  // candidato), Enter abre o veículo, 1-8 escolhem (com a confirmação), Esc volta um passo (fecha a gaveta da simulação,
  // cancela a confirmação, volta do veículo para a carga, da carga para a fila). Nada disso enquanto se digita (busca) e
  // as setas não são tomadas do mapa quando o foco está nele (lá elas movem o mapa).
  function candidatosDaTecla() {
    if (!estado.carga || !estado.sug || dados.tv || (estado.feito && estado.feito.id === estado.carga)) return [];
    return estado.sug.r.candidatos.slice(0, TOP_CAND);
  }
  document.addEventListener('keydown', (ev) => {
    if (ev.ctrlKey || ev.metaKey || ev.altKey || dados.tv) return;
    const ativo = document.activeElement;
    if (ev.key === 'Escape') {
      if (fecharSimulacao()) {  // o botão que abriu a gaveta foi repintado: o foco volta para o próximo passo
        const a = document.activeElement;
        if (!a || a === document.body || (gaveta && gaveta.contains(a))) { const b = lado.querySelector('[data-acao-carga]'); if (b) b.focus({ preventScroll: true }); }
        return;
      }
      if (digitando(ativo)) return;
      if (estado.confirmar && !estado.salvando) cancelarConfirmacao();
      else voltarUmPasso();
      return;
    }
    // "/" vai para a busca (não rouba o "/" de quem já está digitando num campo)
    if (ev.key === '/' && busca && !digitando(ativo)) { ev.preventDefault(); busca.focus(); busca.select(); return; }
    if (ev.defaultPrevented || digitando(ativo) || caixaMapa.contains(ativo) || (gaveta && !gaveta.hidden)) return;
    const cands = candidatosDaTecla();
    if (!cands.length) return;
    const naLinha = ativo && ativo.closest ? ativo.closest('[data-cand-placa]') : null;
    const atual = estado.sel || (naLinha ? naLinha.dataset.candPlaca : null);
    const i = cands.findIndex((k) => k.placa === atual);
    if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
      ev.preventDefault();
      const j = i < 0 ? 0 : Math.min(cands.length - 1, Math.max(0, i + (ev.key === 'ArrowDown' ? 1 : -1)));
      if (estado.sel) { if (cands[j].placa !== estado.sel) selecionarVeiculo(cands[j].placa); return; }
      const b = lado.querySelector(`[data-cand-placa="${CSS.escape(cands[j].placa)}"] .cand-abrir`);
      if (b) { b.focus({ preventScroll: true }); b.scrollIntoView({ block: 'nearest' }); }
    } else if (ev.key === 'Enter') {
      if (estado.sel || (ativo && ativo !== document.body && ativo.matches('button, a, summary, [tabindex]'))) return;  // o próprio botão abre
      ev.preventDefault();
      selecionarVeiculo(cands[Math.max(0, i)].placa);
    } else if (/^[1-8]$/.test(ev.key)) {
      const k = cands[Number(ev.key) - 1];
      if (!k || !podeUsar() || estado.salvando) return;
      ev.preventDefault();
      if (estado.sel && estado.sel !== k.placa) voltarUmPasso();
      pedirUsar(k.placa);
    }
  });
  // fecha o menu de camadas ao clicar fora dele
  document.addEventListener('click', (ev) => document.querySelectorAll('details.mapa-camadas[open]').forEach((d) => { if (!d.contains(ev.target)) d.open = false; }));

  // ---- celular (<= 860 px): o painel vira uma folha sobre o mapa, em 3 alturas (fechada: só a alça com o resumo; meio;
  // cheia). A alça é um botão: tocar/Enter passa para a próxima (fechada -> meio -> cheia -> fechada), as setas ↑/↓ abrem
  // e fecham, e dá para arrastar (solta na altura mais perto; um peteleco sobe ou desce um passo). Abrir algo (veículo,
  // carga, lista) leva a folha ao meio, e o mapa enquadra o que sobra acima dela (enquadrar/centrar).
  const folha = document.querySelector('[data-mapa-folha]');
  const alca = document.querySelector('[data-folha-alca]');
  const celular = window.matchMedia('(max-width: 860px)');
  const FOLHAS = ['fechada', 'meio', 'cheia'];
  const NOME_FOLHA = { fechada: 'Fechado', meio: 'Aberto pela metade', cheia: 'Aberto inteiro' };
  const PROXIMA_FOLHA = { fechada: 'abre pela metade', meio: 'abre inteiro', cheia: 'fecha' };
  const folhaAtiva = () => Boolean(folha && alca && celular.matches);
  const estadoFolha = () => (folha && FOLHAS.includes(folha.dataset.folha) ? folha.dataset.folha : 'meio');
  function tituloDoPainel() {
    const t = lado.querySelector('.mapa-topo h2, .mapa-topo .placa-mapa');
    if (t) return t.textContent;
    return lado.dataset.painel === 'resumo' ? (estado.resumoFolha || 'Frota') : 'Painel';
  }
  function atualizarAlca() {
    if (!alca) return;
    const e = estadoFolha();
    const titulo = tituloDoPainel();
    alca.querySelector('[data-folha-titulo]').textContent = titulo;
    alca.setAttribute('aria-expanded', String(e !== 'fechada'));
    alca.setAttribute('aria-label', `Painel: ${titulo}. ${NOME_FOLHA[e]}; ativar ${PROXIMA_FOLHA[e]}. As setas para cima e para baixo também abrem e fecham.`);
  }
  function folhaEm(e) {
    if (!folha || !FOLHAS.includes(e)) return;
    folha.dataset.folha = e;
    estado.abertos.folha = e;
    guardarAbertos(estado.abertos);
    atualizarAlca();
  }
  // abriu algo pelo mapa ou pela lista: a folha fica no meio (fechada esconderia o painel; cheia, o mapa)
  function mostrarNaFolha() { if (folhaAtiva() && estadoFolha() !== 'meio') folhaEm('meio'); }
  function focarPainel() {
    if (folhaAtiva() && estadoFolha() === 'fechada') folhaEm('meio');
    lado.focus({ preventScroll: true });
  }
  // Quanto da parte de baixo do mapa a folha cobre (pela altura de destino, não a da animação)
  function folgaFolha() {
    if (!folhaAtiva()) return 0;
    const alto = caixaMapa.clientHeight;
    const e = estadoFolha();
    return Math.round(e === 'fechada' ? alca.offsetHeight : Math.min(alto * (e === 'meio' ? 0.45 : 0.6), alto * 0.6));
  }
  function enquadrar(limites, opcoes = {}) {
    const baixo = folgaFolha();
    mapa.fitBounds(limites, baixo ? { ...opcoes, paddingBottomRight: [0, baixo] } : opcoes);
  }
  function centrar(ponto, zoom) {  // o ponto fica no meio da parte do mapa que aparece acima da folha
    const baixo = folgaFolha();
    mapa.setView(baixo ? mapa.unproject(mapa.project(ponto, zoom).add([0, baixo / 2]), zoom) : ponto, zoom);
  }
  if (folha && alca) {
    if (FOLHAS.includes(estado.abertos.folha)) folha.dataset.folha = estado.abertos.folha;
    let arrasto = null;
    let semCliqueAte = 0;
    alca.addEventListener('pointerdown', (ev) => {
      if (!folhaAtiva() || ev.button > 0) return;
      arrasto = { y: ev.clientY, alto: folha.offsetHeight, t: performance.now(), movido: false };
      try { alca.setPointerCapture(ev.pointerId); } catch (_) { /* segue sem captura */ }
    });
    alca.addEventListener('pointermove', (ev) => {
      if (!arrasto) return;
      const dy = ev.clientY - arrasto.y;
      if (!arrasto.movido && Math.abs(dy) < 6) return;  // menos que isso é toque, não arrasto
      arrasto.movido = true;
      folha.classList.add('arrastando');
      folha.style.height = `${Math.max(alca.offsetHeight, Math.min(folha.parentElement.clientHeight, arrasto.alto - dy))}px`;
    });
    const soltar = (ev) => {
      if (!arrasto) return;
      const a = arrasto;
      arrasto = null;
      folha.classList.remove('arrastando');
      if (!a.movido) return;
      semCliqueAte = performance.now() + 400;  // o click que vem depois do arrasto não conta como toque
      const fracao = folha.offsetHeight / folha.parentElement.clientHeight;
      folha.style.height = '';
      const velocidade = (ev.clientY - a.y) / Math.max(1, performance.now() - a.t);  // px/ms; positivo = para baixo
      const i = FOLHAS.indexOf(estadoFolha());
      let alvo = fracao < 0.25 ? 'fechada' : (fracao < 0.72 ? 'meio' : 'cheia');
      // peteleco curto (não chegou a outra altura): sobe ou desce um passo mesmo assim
      if (alvo === estadoFolha() && Math.abs(velocidade) > 0.6) alvo = FOLHAS[Math.max(0, Math.min(2, i + (velocidade > 0 ? -1 : 1)))];
      folhaEm(alvo);
    };
    alca.addEventListener('pointerup', soltar);
    alca.addEventListener('pointercancel', soltar);
    alca.addEventListener('click', () => {
      if (performance.now() < semCliqueAte) return;
      folhaEm(FOLHAS[(FOLHAS.indexOf(estadoFolha()) + 1) % FOLHAS.length]);
    });
    alca.addEventListener('keydown', (ev) => {
      const i = FOLHAS.indexOf(estadoFolha());
      if (ev.key === 'ArrowUp' || ev.key === 'ArrowDown') {
        ev.preventDefault();
        folhaEm(FOLHAS[Math.max(0, Math.min(2, i + (ev.key === 'ArrowUp' ? 1 : -1)))]);
      }
    });
    // os controles de baixo do mapa (legenda, créditos do OpenStreetMap) sobem junto com a folha
    new ResizeObserver(() => document.documentElement.style.setProperty('--folha-px', `${folhaAtiva() ? folha.offsetHeight : 0}px`)).observe(folha);
    atualizarAlca();
  }
  if (!dados.tv) {
    // Altura do topo (quebra em 2-3 linhas no celular): o mapa ocupa exatamente o resto, sem rolagem dupla
    const topo = document.querySelector('.topo');
    if (topo) {
      const medirTopo = () => document.documentElement.style.setProperty('--alto-topo', `${topo.offsetHeight}px`);
      new ResizeObserver(medirTopo).observe(topo);
      medirTopo();
    }
    // Teclado virtual (celular): quanto dele cobre a tela, para o menu da busca caber acima dele
    if (window.visualViewport) {
      const vv = window.visualViewport;
      const medirTeclado = () => document.documentElement.style.setProperty('--teclado',
        `${Math.max(0, Math.round(window.innerHeight - vv.height - vv.offsetTop))}px`);
      vv.addEventListener('resize', medirTeclado);
      medirTeclado();
    }
    // "PCs/PVs recentes" (base.html): no celular a aba vira um botão no topo, em vez de flutuar sobre o mapa e a folha
    const aba = document.getElementById('aba-recentes');
    if (aba && topo) {
      const pai = aba.parentNode;
      const depois = aba.nextSibling;
      const mover = () => {
        if (celular.matches) { if (aba.parentNode !== topo) topo.append(aba); } else if (aba.parentNode !== pai) pai.insertBefore(aba, depois);
      };
      if (celular.addEventListener) celular.addEventListener('change', mover);
      mover();
    }
    const pular = document.querySelector('[data-pular-painel]');
    if (pular) pular.addEventListener('click', (ev) => { ev.preventDefault(); focarPainel(); });
  }

  // A frota é relida a cada minuto (o servidor guarda 2 min; o rastreador manda posição a cada ~2 min).
  setInterval(() => { if (document.visibilityState === 'visible') carregarFrota(); }, 60000);
  setInterval(() => { if (document.visibilityState === 'visible') carregarColetas(); }, 120000);
  setInterval(marcarLido, 15000);
  if (dados.tv) {
    setInterval(() => { if (!estado.sel && !estado.carga) verNucleo(); }, 300000);
    iniciarTV();
  }
  desenharChips();  // filtros que vieram na URL
  carregarColetas().then(carregarFrota);
}

// Cidade da última posição (POSICOES_RASTREADOR.CIDADE vem "VINHEDO/SP" ou "VINHEDO"): curta para o mapa, com UF para o painel.
function cidadeCurta(c) {
  return c ? nomeProprio(String(c).split('/')[0].trim()) : '';
}
function cidadeComUf(c) {
  if (!c) return '';
  const [nome, uf] = String(c).split('/');
  return uf && uf.trim() ? `${nomeProprio(nome.trim())} – ${uf.trim().toUpperCase()}` : nomeProprio(nome.trim());
}
// Cidade de um grupo: a mais comum, com "+N" se houver outras ("Campinas +2"); '' se ninguém tem cidade.
function cidadeDoGrupo(itens) {
  const conta = new Map();
  itens.forEach((v) => { const c = cidadeCurta(v.cidade); if (c) conta.set(c, (conta.get(c) || 0) + 1); });
  if (!conta.size) return '';
  const [maior] = [...conta.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  return conta.size === 1 ? maior[0] : `${maior[0]} +${conta.size - 1}`;
}

// 'AAAA-MM-DD' no fuso do computador (o toISOString daria a data de Greenwich: depois das 21h já seria amanhã).
function dataLocal(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

// hoje / amanha / depois / atrasada / semdata para a data da coleta ('AAAA-MM-DD').
function diaDaColeta(data, agora = new Date()) {
  if (!data) return 'semdata';
  const hoje = dataLocal(agora);
  if (data < hoje) return 'atrasada';
  if (data === hoje) return 'hoje';
  const amanha = new Date(agora.getFullYear(), agora.getMonth(), agora.getDate() + 1);
  return data === dataLocal(amanha) ? 'amanha' : 'depois';
}

// A coleta entra no período de N dias (hoje e os N-1 seguintes)? Sem data entra sempre; vencida fica de fora (tem grupo próprio).
function coletaNoPeriodo(data, dias, agora = new Date()) {
  if (!data) return true;
  if (data < dataLocal(agora)) return false;
  return data <= dataLocal(new Date(agora.getFullYear(), agora.getMonth(), agora.getDate() + dias - 1));
}

// O que vai escrito dentro do losango da carga: H hoje, A amanhã, ? sem data, senão o dia do mês (vencida também).
function letraDaCarga(dia, data) {
  if (dia === 'hoje') return 'H';
  if (dia === 'amanha') return 'A';
  if (dia === 'semdata' || !data) return '?';
  return data.slice(8, 10);
}

// Amostra do veículo sem sinal (legenda e painel): pílula tracejada com o ícone de sinal cortado, igual ao marcador.
function amostraSemSinal() {
  return el('i', { class: 'vei-marca amostra st-viagem sem-sinal', 'aria-hidden': 'true' }, el('i', { class: 'vei-ponto' }), el('i', { class: 'ico-sem-sinal' }));
}

// Blocos recolhidos/abertos do painel, lembrados neste navegador (localStorage pode faltar: aba anônima, bloqueio).
function lerAbertos() {
  try {
    const salvo = JSON.parse(localStorage.getItem(CHAVE_ABERTOS) || '{}');
    return salvo && typeof salvo === 'object' && !Array.isArray(salvo) ? salvo : {};
  } catch (_) { return {}; }
}
function guardarAbertos(abertos) {
  try { localStorage.setItem(CHAVE_ABERTOS, JSON.stringify(abertos)); } catch (_) { /* fica só nesta visita */ }
}

function semAcentoMapa(t) {
  return String(t ?? '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
}

iniciarMapa();
