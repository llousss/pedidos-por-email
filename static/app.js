'use strict';

// Todo POST leva este cabeçalho: o servidor recusa POST sem ele (proteção contra CSRF).
// Texto vindo do e-mail entra na página só por textContent/createElement (nunca innerHTML).
async function api(url, opcoes = {}) {
  const resposta = await fetch(url, {
    method: opcoes.method || (opcoes.json !== undefined || opcoes.body ? 'POST' : 'GET'),
    headers: { 'X-Requested-With': 'pedidos-email', ...(opcoes.json !== undefined ? { 'Content-Type': 'application/json' } : {}) },
    body: opcoes.json !== undefined ? JSON.stringify(opcoes.json) : opcoes.body,
    signal: opcoes.signal,
  });
  let dados = {};
  try { dados = await resposta.json(); } catch (_) { /* resposta sem JSON */ }
  // volta para a mesma tela com a query (o ?tv=1 da TV, os filtros do mapa); o hash não vai ao servidor
  if (resposta.status === 401) { window.location.href = '/login?proximo=' + encodeURIComponent(location.pathname + location.search); }
  if (!resposta.ok) { const erro = new Error(dados.erro || `Erro ${resposta.status}`); erro.dados = dados; throw erro; }
  return dados;
}

let temporizadorAviso;
let avisoComAcaoAte = 0;
// acao (opcional): { rotulo: 'Desfazer', fazer: () => ..., ms: 10000 } vira um botão no aviso, que fica na tela pelo
// tempo dado. Outro aviso o substitui (o resultado de uma ação da pessoa vale mais); recado automático que não deve
// apagar o "Desfazer" confere antes avisoComAcaoNaTela().
const avisoComAcaoNaTela = () => Date.now() < avisoComAcaoAte;
function fecharAvisoComAcao() {
  if (!avisoComAcaoNaTela()) return;
  avisoComAcaoAte = 0;
  clearTimeout(temporizadorAviso);
  document.getElementById('aviso').hidden = true;
}
function avisar(texto, erro = false, acao = null) {
  const caixa = document.getElementById('aviso');
  avisoComAcaoAte = acao ? Date.now() + (acao.ms || 10000) : 0;
  caixa.textContent = texto;
  if (acao) {
    const botao = document.createElement('button');
    botao.type = 'button';
    botao.className = 'aviso-acao';
    botao.textContent = acao.rotulo;
    botao.addEventListener('click', () => { avisoComAcaoAte = 0; caixa.hidden = true; acao.fazer(); }, { once: true });
    caixa.append(' ', botao);
  }
  caixa.classList.toggle('erro', erro);
  caixa.classList.toggle('com-acao', Boolean(acao));
  caixa.hidden = false;
  clearTimeout(temporizadorAviso);
  temporizadorAviso = setTimeout(() => { caixa.hidden = true; avisoComAcaoAte = 0; }, acao ? (acao.ms || 10000) : erro ? 8000 : 3500);
}

function tempoRelativo(iso) {
  const minutos = Math.round((Date.now() - new Date(iso)) / 60000);
  if (Number.isNaN(minutos)) return null;
  if (minutos < 1) return 'agora';
  if (minutos < 60) return `há ${minutos} min`;
  if (minutos < 12 * 60) return `há ${Math.round(minutos / 60)} h`;
  return null;
}

function el(tag, atributos = {}, ...filhos) {
  const no = document.createElement(tag);
  Object.entries(atributos).forEach(([k, v]) => {
    if (v === null || v === undefined || v === false) return;
    if (k === 'class') no.className = v;
    else if (k === 'text') no.textContent = v;
    else no.setAttribute(k, v === true ? '' : v);
  });
  filhos.forEach((f) => { if (f !== null && f !== undefined) no.append(f); });
  return no;
}

// Copiar: a área de transferência moderna só existe em https/localhost; pela rede (http://IP:PORTA)
// cai no jeito antigo.
async function copiarTexto(texto) {
  try {
    if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(texto); return true; }
  } catch (_) { /* tenta o jeito antigo */ }
  const area = el('textarea', { class: 'copia-oculta', readonly: true });
  area.value = texto;
  document.body.append(area);
  area.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch (_) { ok = false; }
  area.remove();
  return ok;
}

// Na captura: o clique no botão de copiar não abre a mensagem nem a carga que estão por baixo.
document.addEventListener('click', async (ev) => {
  const botao = ev.target.closest('[data-copiar]');
  if (!botao) return;
  ev.preventDefault();
  ev.stopPropagation();
  const texto = botao.dataset.copiar;
  if (await copiarTexto(texto)) {
    avisar(texto.includes(',') ? `Copiado: ${texto}` : `${botao.dataset.rotulo || 'PC'} ${texto} copiada.`);
    botao.classList.add('copiado');
    clearTimeout(botao.copiadoTimer);
    botao.copiadoTimer = setTimeout(() => botao.classList.remove('copiado'), 1500);
  } else {
    avisar(`Não consegui copiar. Selecione o número: ${texto}`, true);
  }
}, true);

// Ordem de coleta da PV (relatório 743 do ERP) em PDF: o link só aparece depois que a PV existe.
function linkOrdemColeta(pv) {
  return el('a', { class: 'pdf-oc', href: `/pv/${encodeURIComponent(pv)}/ordem-coleta.pdf`,
    title: `Baixar a ordem de coleta da PV ${pv} (PDF)`, 'aria-label': `Baixar a ordem de coleta da PV ${pv}`, text: 'PDF' });
}

// "Ver no mapa" (Veículos, fila de e-mails, Encaixe): o mapa abre na carga (#carga-N), numa lista de cargas
// (#cargas-1,2), ou na placa (#placa-X). consulta = o período da tela de origem (dias=N ou de=&ate=): o mapa lê as
// cargas da mesma janela de e-mails, e a carga do link vem mesmo de fora dela (?carga= em /api/mapa/coletas).
function urlMapa(consulta, { carga = null, cargas = null, placa = null } = {}) {
  let alvo = '';
  if (carga) alvo = `#carga-${carga}`;
  else if (cargas && cargas.length) alvo = cargas.length === 1 ? `#carga-${cargas[0]}` : `#cargas-${cargas.join(',')}`;
  else if (placa) alvo = `#placa-${encodeURIComponent(placa)}`;
  return `/mapa${consulta ? `?${consulta}` : ''}${alvo}`;
}
function linkMapa(consulta, alvo, texto = 'Ver no mapa') {
  return el('a', { class: 'link-mapa', href: urlMapa(consulta, alvo), text: texto });
}

// Baixa pelo JavaScript para mostrar o erro (PV cancelada, ERP fora) sem sair da tela.
document.addEventListener('click', async (ev) => {
  const link = ev.target.closest('a.pdf-oc');
  if (!link || ev.button !== 0 || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;
  ev.preventDefault();
  ev.stopPropagation();
  if (link.classList.contains('baixando')) return;
  link.classList.add('baixando');
  try {
    const resposta = await fetch(link.href, { credentials: 'same-origin' });
    if (!resposta.ok || !(resposta.headers.get('Content-Type') || '').includes('pdf')) {
      let erro = 'Não consegui gerar a ordem de coleta agora.';
      try { erro = (await resposta.json()).erro || erro; } catch (_) { /* resposta sem JSON */ }
      avisar(erro, true);
      return;
    }
    const nome = (/filename="([^"]+)"/.exec(resposta.headers.get('Content-Disposition') || '') || [])[1] || 'ordem_coleta.pdf';
    const url = URL.createObjectURL(await resposta.blob());
    const temp = el('a', { href: url, download: nome });
    document.body.append(temp);
    temp.click();
    temp.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  } catch (_) {
    avisar('Não consegui baixar a ordem de coleta (sem conexão com o servidor).', true);
  } finally {
    link.classList.remove('baixando');
  }
}, true);

// Gravou PC/PV no ERP: o painel "PCs/PVs recentes" se atualiza e abre com o código para copiar.
function pcGravada(pc, pv) {
  if (pc || pv) document.dispatchEvent(new CustomEvent('pc-gravada', { detail: { pc, pv } }));
}

function digitando(alvo) {
  return alvo && (alvo.isContentEditable || /^(INPUT|SELECT|TEXTAREA)$/.test(alvo.tagName));
}

// ------------------------------------------------------------------ fila
function iniciarFila() {
  // "há 5 min" na tela e a data/hora no title; refeito a cada minuto para não ficar "agora" por horas.
  const marcarTempos = () => document.querySelectorAll('time[data-quando]').forEach((t) => {
    if (!t.dataset.abs) t.dataset.abs = t.textContent;
    const relativo = tempoRelativo(t.dataset.quando);
    t.textContent = relativo || t.dataset.abs;
    t.title = relativo ? t.dataset.abs : '';
  });
  marcarTempos();
  setInterval(marcarTempos, 60000);

  // Altura do topo fixo (o cabeçalho do dia nas Concluídas gruda logo abaixo dele).
  const topoFila = document.querySelector('.topo');
  const medirTopo = () => {
    const alto = getComputedStyle(topoFila).position === 'sticky' ? `${topoFila.offsetHeight}px` : '0px';
    document.documentElement.style.setProperty('--alto-topo', alto);
    document.documentElement.style.setProperty('--alto-fixo', alto);  // na fila só o topo é fixo
  };
  new ResizeObserver(medirTopo).observe(topoFila);
  medirTopo();

  const dialogo = document.getElementById('envio');
  const formEnvio = document.getElementById('form-envio');
  const erroEnvio = formEnvio.querySelector('[data-erro-envio]');
  document.querySelector('[data-abrir="envio"]').addEventListener('click', () => dialogo.showModal());
  dialogo.querySelector('[data-fechar]').addEventListener('click', () => dialogo.close());
  dialogo.addEventListener('close', () => { formEnvio.reset(); erroEnvio.hidden = true; });
  formEnvio.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const botao = ev.target.querySelector('[type=submit]');
    botao.disabled = true; botao.textContent = 'Lendo…';
    erroEnvio.hidden = true;
    try {
      const dados = await api('/api/upload', { body: new FormData(ev.target) });
      window.location.href = `/mensagem/${dados.id}`;
    } catch (erro) {
      // Dentro do diálogo: o aviso flutuante ficaria atrás do modal.
      erroEnvio.textContent = erro.message; erroEnvio.hidden = false;
      botao.disabled = false; botao.textContent = 'Enviar';
    }
  });

  // Abas: a escolhida fica no enderecoço (#prontas), então F5 e "voltar" da mensagem caem na mesma aba.
  const abas = [...document.querySelectorAll('[data-aba]')];
  const chavesAbas = abas.map((a) => a.dataset.aba);
  const notaEmails = document.querySelector('[data-nota-periodo="emails"]');
  const notaConcluidas = document.querySelector('[data-nota-periodo="concluidas"]');
  function abrirAba(chave, foco = false) {
    abas.forEach((a) => {
      const ativa = a.dataset.aba === chave;
      a.setAttribute('aria-selected', ativa);
      a.tabIndex = ativa ? 0 : -1;
      document.querySelector(`[data-painel="${a.dataset.aba}"]`).hidden = !ativa;
      if (ativa && foco) a.focus();
      if (ativa) a.scrollIntoView({ block: 'nearest', inline: 'nearest' });  // celular: abas rolam de lado
    });
    // Concluídas filtra pela data do cadastro; as outras abas, pelo recebimento do e-mail.
    notaEmails.hidden = chave === 'concluidas';
    notaConcluidas.hidden = chave !== 'concluidas';
    if (window.location.hash !== `#${chave}`) history.replaceState(null, '', `#${chave}`);
    try { sessionStorage.setItem('fila:aba', chave); } catch (_) { /* sem storage: só não lembra */ }
    if (chave === 'concluidas') setTimeout(() => carregarConcluidas());  // depois do início da tela
  }
  function abaInicial() {
    const pedida = window.location.hash.slice(1);
    if (chavesAbas.includes(pedida)) return pedida;
    let lembrada = null;  // "← Fila" da mensagem volta sem o #: usa a última aba aberta nesta sessão
    try { lembrada = sessionStorage.getItem('fila:aba'); } catch (_) { /* segue sem */ }
    if (chavesAbas.includes(lembrada)) return lembrada;
    // sem aba no enderecoço: a primeira que tem algo a fazer
    return ['conferir', 'repetidas', 'prontas'].find((c) => document.querySelector(`[data-fila-grupo="${c}"]`).children.length)
      || 'concluidas';
  }
  abas.forEach((a, i) => {
    a.addEventListener('click', () => abrirAba(a.dataset.aba));
    a.addEventListener('keydown', (ev) => {
      const passo = { ArrowRight: 1, ArrowLeft: -1 }[ev.key];
      if (passo) { ev.preventDefault(); abrirAba(chavesAbas[(i + passo + abas.length) % abas.length], true); }
      if (ev.key === 'Home' || ev.key === 'End') { ev.preventDefault(); abrirAba(chavesAbas[ev.key === 'Home' ? 0 : abas.length - 1], true); }
    });
  });
  window.addEventListener('hashchange', () => {
    const pedida = window.location.hash.slice(1);
    if (chavesAbas.includes(pedida)) abrirAba(pedida);
  });
  abrirAba(abaInicial());

  // Período: atalho troca na hora; "Escolher datas…" mostra as duas datas e espera o Filtrar.
  const periodo = document.querySelector('[data-periodo]');
  const datas = periodo.querySelector('.periodo-datas');
  periodo.querySelector('select').addEventListener('change', (ev) => {
    const escolher = ev.target.value === 'datas';
    datas.hidden = !escolher;
    datas.querySelectorAll('input').forEach((i) => { i.disabled = !escolher; });
    if (escolher) datas.querySelector('input').focus();
    else periodo.submit();
  });

  const remontar = document.querySelector('[data-remontar]');
  remontar.addEventListener('click', async () => {
    if (!window.confirm('Refazer o de-para de todas as cargas pendentes consultando o ERP agora?\n\n'
      + 'O que foi editado ou confirmado nessas cargas volta para a sugestão do sistema. Cargas já cadastradas não mudam.')) return;
    remontar.disabled = true; remontar.textContent = 'Atualizando…';
    try {
      const r = await api('/api/remontar', { json: {} });
      avisar(`${r.remontadas} carga(s) atualizada(s) pelo ERP.` + (r.falhas ? ` ${r.falhas} com falha (veja o log).` : ''), r.falhas > 0);
      resumo.dataset.versao = '';
      atualizar();
    } catch (erro) {
      avisar(erro.message, true);
    } finally {
      remontar.disabled = false; remontar.textContent = 'Atualizar propostas';
    }
  });

  const resumo = document.querySelector('.resumo');
  function pcs(m) {
    if (!m.pcs || !m.pcs.length) return null;
    const caixa = el('span', { class: 'pcs' }, el('span', { class: 'pcs-rotulo', text: 'PC' }));
    m.pcs.slice(0, 3).forEach((c) => caixa.append(' ', el('button', { type: 'button', class: 'pc-mini mono', 'data-copiar': c,
      title: 'Copiar o número da PC', 'aria-label': `Copiar PC ${c}`, text: String(c) })));
    if (m.pcs.length > 1) {
      const todas = m.pcs.join(', ');
      caixa.append(' ', el('button', { type: 'button', class: 'pc-mini todas', 'data-copiar': todas, title: `Copiar todas: ${todas}`,
        'aria-label': `Copiar as ${m.pcs.length} PCs`, text: `copiar todas (${m.pcs.length})` }));
    }
    return caixa;
  }
  // cargas pendentes do e-mail no mapa (mesmo período da fila); igual ao macro linha_mensagem de fila.html
  const noMapa = (m) => (m.mapa && m.mapa.length
    ? linkMapa(resumo.dataset.filtro, { cargas: m.mapa }, m.mapa.length > 1 ? `Ver no mapa (${m.mapa.length})` : 'Ver no mapa') : null);
  function linha(m) {
    const quando = m.recebido_em || '';
    const tempo = el('time', { class: 'sutil num', 'data-quando': quando,
      text: `${quando.slice(8, 10)}/${quando.slice(5, 7)} ${quando.slice(11, 16)}` });
    const chips = el('span', { class: 'chips', id: `chips-${m.id}` }, ...m.chips.map((c) => el('span', { class: `chip ${c.classe}`, title: c.texto, text: c.texto })));
    const destaque = m.abas.includes('conferir') ? ' destaque' : (m.abas.includes('repetidas') ? ' destaque destaque-dup' : '');
    return el('div', { class: `linha-msg${destaque}`, 'data-msg': m.id },
      el('a', { class: 'linha-msg-principal', href: `/mensagem/${m.id}`, 'aria-describedby': `chips-${m.id}` },
        el('strong', { text: m.cliente }), el('span', { class: 'assunto', title: m.assunto, text: m.assunto })),
      el('div', { class: 'linha-msg-lado' }, ...[pcs(m), chips, noMapa(m), tempo].filter(Boolean)));
  }
  const textoBarra = document.querySelector('.barra p');
  const ultimaLeitura = document.querySelector('[data-gmail-ultima]');
  const avisoConexao = el('span', { class: 'texto-erro', hidden: true });
  textoBarra.append(avisoConexao);
  let semConexaoDesde = null;
  async function atualizar() {
    if (dialogo.open || document.visibilityState !== 'visible') return;
    try {
      const dados = await api(`/api/fila?${resumo.dataset.filtro}&versao=${encodeURIComponent(resumo.dataset.versao)}`);
      semConexaoDesde = null; avisoConexao.hidden = true;
      if (ultimaLeitura && dados.gmail_ultima) {
        const hoje = dados.gmail_ultima.slice(0, 10) === new Date().toLocaleDateString('sv-SE');
        ultimaLeitura.textContent = ` · última leitura ${hoje ? '' : `${diaMes(dados.gmail_ultima)} `}${hora(dados.gmail_ultima)}`;
      }
      if (dados.igual) return;
      resumo.dataset.versao = dados.versao;
      Object.entries(dados.resumo).forEach(([k, v]) => {
        const alvo = resumo.querySelector(`[data-resumo="${k}"]`);
        if (alvo) alvo.textContent = v;
        const quadro = resumo.querySelector(`[data-resumo-quadro="${k}"]`);
        if (quadro && quadro.dataset.classe) quadro.classList.toggle(quadro.dataset.classe, Boolean(v));
        if (quadro && k === 'erros') quadro.hidden = !v;
      });
      const fora = document.querySelector('[data-fora-periodo]');
      fora.hidden = !dados.resumo.fora_periodo;
      fora.querySelector('[data-fora-n]').textContent = dados.resumo.fora_periodo;
      if (dados.resumo.fora_link) fora.querySelector('[data-fora-link]').href = `/?${dados.resumo.fora_link}`;
      const nConc = document.querySelector('[data-fila-n="concluidas"]');
      nConc.textContent = dados.resumo.concluidas;
      nConc.toggleAttribute('data-zero', !dados.resumo.concluidas);
      if (!painelConc.hidden) carregarConcluidas();
      // A lista é refeita: guarda a linha com o foco para devolvê-lo depois.
      const focoMsg = document.activeElement && document.activeElement.closest('[data-msg]');
      const focoId = focoMsg && focoMsg.dataset.msg;
      const focoPainel = focoMsg && focoMsg.closest('[data-fila-grupo]');
      chavesAbas.filter((aba) => aba !== 'concluidas').forEach((aba) => {
        const lista = dados.mensagens.filter((m) => m.abas.includes(aba));
        document.querySelector(`[data-fila-grupo="${aba}"]`).replaceChildren(...lista.map(linha));
        const n = document.querySelector(`[data-fila-n="${aba}"]`);
        // cargas, igual aos quadros; Conferir sem carga mas com e-mail (lendo / erro) mostra os e-mails
        const porEmail = aba === 'ignoradas' || (aba === 'conferir' && !dados.resumo.conferir && lista.length > 0);
        const total = porEmail ? lista.length : dados.resumo[aba];
        n.textContent = porEmail && aba === 'conferir' ? `${total} ✉` : total;
        n.title = porEmail ? 'e-mails' : 'cargas';
        n.toggleAttribute('data-zero', !total);
        const emails = document.querySelector(`[data-fila-emails="${aba}"]`);
        if (emails) { emails.textContent = `${lista.length} e-mail(s) nesta aba`; emails.hidden = !lista.length; }
        document.querySelector(`[data-fila-vazio="${aba}"]`).hidden = lista.length > 0;
      });
      if (focoId && focoPainel) {
        const volta = focoPainel.querySelector(`[data-msg="${focoId}"] a`);
        if (volta) volta.focus({ preventScroll: true });
      }
      marcarTempos();
    } catch (_) {
      // Fica com o que já está na tela e tenta de novo no próximo ciclo, mas avisa que pode estar velho.
      semConexaoDesde = semConexaoDesde || new Date().toTimeString().slice(0, 5);
      avisoConexao.textContent = ` · sem conexão com o sistema desde ${semConexaoDesde}`;
      avisoConexao.hidden = false;
    }
  }

  // ---- aba Concluídas: uma linha por PC, agrupada pelo dia do cadastro e, dentro do dia, pelo e-mail.
  const painelConc = document.querySelector('[data-painel="concluidas"]');
  const conc = { itens: [], total: null, limite: 500, mais: false, carregado: false, carregando: false };
  const caixaConc = painelConc.querySelector('[data-concluidas]');
  const buscaConc = painelConc.querySelector('[data-concluidas-busca]');
  const situacaoConc = painelConc.querySelector('[data-concluidas-situacao]');
  const usuarioConc = painelConc.querySelector('[data-concluidas-usuario]');
  const totaisConc = painelConc.querySelector('[data-concluidas-totais]');
  const vazioConc = painelConc.querySelector('[data-concluidas-vazio]');
  const maisConc = painelConc.querySelector('[data-concluidas-mais]');
  const semAcento = (t) => String(t ?? '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
  const diaMes = (iso) => `${iso.slice(8, 10)}/${iso.slice(5, 7)}`;
  const hora = (iso) => (iso || '').slice(11, 16);
  const plural = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;

  function rotuloDia(dia) {
    if (!dia) return 'Sem data';
    const d = new Date(`${dia}T12:00:00`);
    const hoje = new Date();
    hoje.setHours(12, 0, 0, 0);
    const atras = Math.round((hoje - d) / 86400000);
    const semana = `${['Dom', 'Seg', 'Ter', 'Qua', 'Qui', 'Sex', 'Sáb'][d.getDay()]} ${diaMes(dia)}`;
    if (atras === 0) return `Hoje · ${semana}`;
    if (atras === 1) return `Ontem · ${semana}`;
    return semana;
  }

  function botaoCopiarVarias(pcs, texto) {
    const todas = pcs.join(', ');
    return el('button', { type: 'button', class: 'pc-mini todas', 'data-copiar': todas, title: `Copiar: ${todas}`, text: texto });
  }

  function linhaPc(i) {
    const cadastrada = i.status === 'cadastrada' && i.pc;
    const pc = cadastrada
      ? el('button', { type: 'button', class: 'pc-mini mono pc-grande', 'data-copiar': i.pc, title: 'Copiar o número da PC',
        'aria-label': `Copiar PC ${i.pc}${i.ref ? `, ref. ${i.ref}` : ''}, ${i.destino}`, text: String(i.pc) })
      : el('span', { class: 'chip cinza', text: i.status === 'gravando' ? 'Gravando…' : 'Descartada' });
    const quem = i.usuario || '—';  // "Descartada" já aparece na coluna PC
    return el('tr', { class: `linha-pc${i.status === 'descartada' ? ' descartada' : ''}` },
      el('td', { class: 'c-pc' }, pc),
      el('td', { class: 'c-ref' }, el('span', { class: 'mono', text: i.ref || '—' }),
        i.de > 1 ? el('span', { class: 'sutil', title: `carga ${i.n} de ${i.de} do e-mail`, text: ` ${i.n}/${i.de}` }) : null),
      el('td', { class: 'c-dest' }, el('b', { text: i.destino }), el('span', { class: 'sutil', text: i.cidade || '' })),
      el('td', { class: 'c-prod' }, el('span', { text: i.produto }),
        el('span', { class: 'sutil', text: [i.peso, i.produto_extra].filter(Boolean).join(' · ') })),
      el('td', { class: 'c-col' }, el('span', { class: 'num', text: i.coleta || '—' }), el('span', { class: 'sutil', text: i.veiculo || '' })),
      el('td', { class: 'c-quem' }, el('span', { text: quem }), el('span', { class: 'sutil num', text: hora(i.quando) }),
        i.motivo ? el('span', { class: 'sutil motivo', text: i.motivo }) : null));
  }

  function tabelaDoDia(dia, porMensagem) {
    const itensDia = [...porMensagem.values()].flat();
    const pcs = itensDia.filter((i) => i.status === 'cadastrada' && i.pc).map((i) => i.pc);
    const descartadas = itensDia.filter((i) => i.status === 'descartada').length;
    const porUsuario = {};
    itensDia.filter((i) => i.status === 'cadastrada').forEach((i) => { porUsuario[i.usuario] = (porUsuario[i.usuario] || 0) + 1; });
    const resumoDia = [plural(pcs.length, 'PC', 'PCs'), descartadas ? plural(descartadas, 'descartada', 'descartadas') : '',
      Object.entries(porUsuario).sort((a, b) => b[1] - a[1]).map(([u, n]) => `${u} ${n}`).join(' · ')].filter(Boolean).join(' · ');
    const id = `dia-${dia}`;
    const tabela = el('table', { class: 'concluidas', 'aria-labelledby': id },
      el('thead', {}, el('tr', {}, ...['PC', 'Ref.', 'Destino', 'Produto', 'Coleta', 'Quem'].map((t) => el('th', { scope: 'col', text: t })))));
    porMensagem.forEach((itens, mensagemId) => {
      const m = itens[0];
      const pcsMsg = itens.filter((i) => i.status === 'cadastrada' && i.pc).map((i) => i.pc);
      const corpo = el('tbody', {},
        el('tr', { class: 'msg-cab' }, el('th', { colspan: 6, scope: 'rowgroup' },
          el('div', { class: 'msg-cab-in' },
            el('span', { class: 'msg-cab-txt' }, el('strong', { text: m.cliente }), ' ', el('span', { class: 'sutil', text: m.assunto })),
            el('span', { class: 'msg-cab-acoes' },
              m.recebido_em ? el('span', { class: 'sutil num', text: `recebido ${diaMes(m.recebido_em)} ${hora(m.recebido_em)}` }) : null,
              pcsMsg.length > 1 ? botaoCopiarVarias(pcsMsg, `Copiar ${pcsMsg.length} PCs`) : null,
              el('a', { href: `/mensagem/${mensagemId}`, text: 'Abrir e-mail →' }))))));
      itens.forEach((i) => corpo.append(linhaPc(i)));
      tabela.append(corpo);
    });
    return el('section', { class: 'dia' },
      el('div', { class: 'dia-cab' }, el('h3', { id, text: rotuloDia(dia) }), el('span', { class: 'sutil', text: resumoDia }),
        pcs.length > 1 ? botaoCopiarVarias(pcs, `Copiar as ${pcs.length} PCs do dia`) : null),
      tabela);
  }

  function preencherUsuarios() {
    const escolhido = usuarioConc.value;
    const nomes = [...new Set(conc.itens.map((i) => i.usuario).filter(Boolean))].sort();
    usuarioConc.replaceChildren(el('option', { value: '', text: 'Todos os usuários' }),
      ...nomes.map((u) => el('option', { value: u, text: u })));
    usuarioConc.value = nomes.includes(escolhido) ? escolhido : '';
  }

  function desenharConcluidas() {
    if (!conc.carregado) return;
    const termos = semAcento(buscaConc.value).split(/\s+/).filter(Boolean);
    const situacao = situacaoConc.value;
    const usuario = usuarioConc.value;
    const lista = conc.itens.filter((i) => (!situacao || i.status === situacao) && (!usuario || i.usuario === usuario)
      && termos.every((t) => i.busca.includes(t)));
    const t = conc.total;
    const porUsuario = Object.entries(t.por_usuario).sort((a, b) => b[1] - a[1]).map(([u, n]) => `${u} ${n}`).join(' · ');
    let texto = [plural(t.cadastradas, 'PC cadastrada', 'PCs cadastradas'), plural(t.descartadas, 'descartada', 'descartadas'),
      plural(t.mensagens, 'e-mail', 'e-mails')].join(' · ') + (porUsuario ? ` — ${porUsuario}` : '');
    if (lista.length !== conc.itens.length) texto += ` · mostrando ${lista.length} de ${conc.itens.length}`;
    if (conc.mais && conc.limite >= 3000) texto += ' · limite de 3000 linhas: reduza o período para ver o resto';
    else if (conc.mais && (termos.length || situacao || usuario)) texto += ` · a busca vale só para as ${conc.itens.length} mais recentes (use "Mostrar mais")`;
    totaisConc.textContent = texto;

    const dias = new Map();
    lista.forEach((i) => {
      const dia = (i.quando || '').slice(0, 10);
      if (!dias.has(dia)) dias.set(dia, new Map());
      const msgs = dias.get(dia);
      if (!msgs.has(i.mensagem_id)) msgs.set(i.mensagem_id, []);
      msgs.get(i.mensagem_id).push(i);
    });
    dias.forEach((msgs) => msgs.forEach((itens) => itens.sort((a, b) => a.n - b.n)));  // na ordem do e-mail
    caixaConc.replaceChildren(...[...dias].map(([dia, msgs]) => tabelaDoDia(dia, msgs)));

    vazioConc.hidden = lista.length > 0;
    vazioConc.replaceChildren();
    if (!lista.length && conc.itens.length) {
      vazioConc.append('Nada encontrado com esse filtro. ', el('button', { type: 'button', class: 'botao peq', 'data-limpar-concluidas': '', text: 'Limpar filtros' }));
    } else if (!lista.length) {
      vazioConc.textContent = 'Nenhuma PC cadastrada ou descartada no período.';
    }
    maisConc.hidden = !conc.mais || conc.limite >= 3000;
  }

  async function carregarConcluidas() {
    if (conc.carregando) return;
    conc.carregando = true;
    maisConc.disabled = true;
    try {
      const r = await api(`/api/concluidas?${resumo.dataset.filtro}&limite=${conc.limite}`);
      conc.itens = r.itens.map((i) => ({ ...i,
        busca: semAcento([i.pc, i.ref, i.destino, i.cidade, i.produto, i.cliente, i.assunto, i.usuario].join(' ')) }));
      conc.total = r.total;
      conc.mais = r.mais;
      conc.carregado = true;
      preencherUsuarios();
      desenharConcluidas();
    } catch (erro) {
      if (!conc.carregado) caixaConc.replaceChildren(el('p', { class: 'texto-erro', text: `Não consegui carregar: ${erro.message}` }));
    } finally {
      conc.carregando = false;
      maisConc.disabled = false; maisConc.textContent = 'Mostrar mais';
    }
  }

  let esperaBusca = null;
  buscaConc.addEventListener('input', () => { clearTimeout(esperaBusca); esperaBusca = setTimeout(desenharConcluidas, 150); });
  buscaConc.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && buscaConc.value) { buscaConc.value = ''; desenharConcluidas(); } });
  situacaoConc.addEventListener('change', desenharConcluidas);
  usuarioConc.addEventListener('change', desenharConcluidas);
  vazioConc.addEventListener('click', (ev) => {
    if (!ev.target.closest('[data-limpar-concluidas]')) return;
    buscaConc.value = ''; situacaoConc.value = ''; usuarioConc.value = '';
    desenharConcluidas();
    buscaConc.focus();
  });
  maisConc.addEventListener('click', () => {
    if (conc.carregando) return;
    conc.limite = Math.min(conc.limite + 500, 3000);
    maisConc.textContent = 'Carregando…';
    carregarConcluidas();
  });
  document.addEventListener('keydown', (ev) => {
    if (ev.key === '/' && !digitando(ev.target) && !ev.ctrlKey && !ev.metaKey) {
      ev.preventDefault();
      (painelConc.hidden ? document.querySelector('[data-busca-emails]') : buscaConc).focus();
    }
  });

  // ---- busca de e-mail: todo o histórico (no servidor); enquanto há busca, as abas saem da frente.
  const campoBusca = document.querySelector('[data-busca-emails]');
  const caixaBusca = document.querySelector('[data-busca-resultado]');
  const listaBusca = caixaBusca.querySelector('[data-busca-lista]');
  const resumoBusca = caixaBusca.querySelector('[data-busca-resumo]');
  const comAbas = [...document.querySelectorAll('[data-com-abas], [data-painel]')];
  let esperaEmails = null, controleBusca = null, abaAntes = null;
  function mostrarBusca(ativa) {
    caixaBusca.hidden = !ativa;
    comAbas.forEach((e) => {
      if (e.dataset.painel) {
        if (ativa) { if (!e.hidden) abaAntes = e.dataset.painel; e.hidden = true; }
      } else e.hidden = ativa;
    });
    if (!ativa && abaAntes) { abrirAba(abaAntes); abaAntes = null; }
  }
  async function buscarEmails() {
    const texto = campoBusca.value.trim();
    if (controleBusca) controleBusca.abort();
    if (texto.length < 2) { mostrarBusca(false); return; }
    mostrarBusca(true);
    resumoBusca.textContent = 'Buscando…';
    controleBusca = new AbortController();
    try {
      const r = await api(`/api/buscar-emails?q=${encodeURIComponent(texto)}`, { signal: controleBusca.signal });
      resumoBusca.textContent = r.mensagens.length
        ? `${r.mensagens.length}${r.limite ? '+' : ''} e-mail(s) com "${texto}" em todo o histórico${r.limite ? ' (mostrando os 50 mais recentes; refine a busca)' : ''}`
        : `Nenhum e-mail com "${texto}".`;
      listaBusca.replaceChildren(...r.mensagens.map(linha));
      marcarTempos();
    } catch (erro) {
      if (erro.name !== 'AbortError') resumoBusca.textContent = `Não consegui buscar: ${erro.message}`;
    }
  }
  const limparBusca = () => { campoBusca.value = ''; buscarEmails(); };
  campoBusca.addEventListener('input', () => { clearTimeout(esperaEmails); esperaEmails = setTimeout(buscarEmails, 300); });
  campoBusca.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && campoBusca.value) { ev.preventDefault(); limparBusca(); } });
  caixaBusca.querySelector('[data-busca-limpar]').addEventListener('click', () => { limparBusca(); campoBusca.focus(); });
  abas.forEach((a) => a.addEventListener('click', () => { if (campoBusca.value) { campoBusca.value = ''; mostrarBusca(false); } }, true));

  setInterval(atualizar, 30000);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') atualizar(); });
}

// ------------------------------------------------------------------ simulação (painel lateral)
function tabelaCampos(titulo, linha) {
  const dl = el('dl', { class: 'campos-sim' });
  Object.entries(linha).forEach(([k, v]) => {
    const vazio = v === null || v === undefined;
    dl.append(el('dt', { text: k }), el('dd', { class: vazio ? 'sutil' : null, text: vazio ? '—' : String(v) }));
  });
  return el('section', {}, el('h4', { text: titulo }), dl);
}

let focoAntesDaGaveta = null;
function mostrarSimulacao(r, titulo, acumular = false) {
  const gaveta = document.getElementById('simulacao');
  const alvo = document.getElementById('simulacao-conteudo');
  if (!acumular) alvo.replaceChildren();
  const bloco = el('section', { class: 'sim-carga' }, el('h3', { text: titulo }));
  if (r.duplicadas && r.duplicadas.length) {
    bloco.append(el('p', { class: 'caixa vermelha', text: 'Atenção: já existe programação com esta referência: ' + r.duplicadas.map((d) => `PC ${d.CODIGO}${d.PV ? ` / PV ${d.PV}` : ''}`).join(', ') }));
  }
  if (r.PROGRAMACAO_CARGA) bloco.append(tabelaCampos('PROGRAMACAO_CARGA (CODIGO = próximo número da filial 1)', r.PROGRAMACAO_CARGA));
  (r.ITEM_PROG_CARGA || []).forEach((item, i) => bloco.append(tabelaCampos(`ITEM_PROG_CARGA — item ${i + 1} (ID_ITEM_PC = próximo número)`, item)));
  if (r.PROGRAMACAO_VEICULO) {
    bloco.append(tabelaCampos('PROGRAMACAO_VEICULO — PV (COD_PV = próximo número da filial 1)', r.PROGRAMACAO_VEICULO));
    (r.ITEM_PROG_VEICULO || []).forEach((item, i) => bloco.append(tabelaCampos(`ITEM_PROG_VEICULO — item ${i + 1} da PV (+ VINCULO_ITEM_PV ligando ao item da PC)`, item)));
    bloco.append(el('p', { class: 'sutil', text: 'Depois: VINCULO_PC_PV (vínculo PV ↔ PC) e a PC com ALOCADO = \'S\' e a placa.' }));
  }
  alvo.append(bloco);
  if (gaveta.hidden) {
    focoAntesDaGaveta = document.activeElement;
    gaveta.hidden = false;
    document.body.classList.add('com-gaveta');
  }
  gaveta.querySelector('[data-fechar-simulacao]').focus();
}
function fecharSimulacao() {
  const gaveta = document.getElementById('simulacao');
  if (gaveta.hidden) return false;
  gaveta.hidden = true;
  document.body.classList.remove('com-gaveta');
  if (focoAntesDaGaveta && focoAntesDaGaveta.isConnected) focoAntesDaGaveta.focus();
  return true;
}

// ------------------------------------------------------------------ revisão da mensagem
function iniciarRevisao() {
  const raiz = document.querySelector('.revisao');
  if (!raiz) return;
  const dados = JSON.parse(document.getElementById('dados-tela').textContent);
  const painelEmail = raiz.querySelector('.email');
  const estreito = window.matchMedia('(max-width: 1099px)');
  const filas = new Map(); // uma requisição por vez por carga
  let atual = null; // carga em foco (atalhos)

  document.getElementById('simulacao').querySelector('[data-fechar-simulacao]').addEventListener('click', fecharSimulacao);

  // Altura do que fica fixo no topo: o painel do e-mail gruda logo abaixo.
  const topo = document.querySelector('.topo');
  const barraMsg = document.querySelector('.barra-msg');
  const medir = () => {
    const fixa = getComputedStyle(barraMsg).position === 'sticky' ? barraMsg.offsetHeight : 0;
    const alto = getComputedStyle(topo).position === 'sticky' ? topo.offsetHeight : 0;
    document.documentElement.style.setProperty('--alto-topo', `${alto}px`);
    document.documentElement.style.setProperty('--alto-fixo', `${alto + fixa}px`);
  };
  new ResizeObserver(medir).observe(barraMsg);
  medir();

  const cargaDe = (alvo) => alvo && alvo.closest('.carga');
  const porId = (id) => document.getElementById(`carga-${id}`);
  const porN = (n) => raiz.querySelector(`.carga[data-n="${n}"]`);
  const trechosDe = (n) => [...painelEmail.querySelectorAll('[data-trecho]')].filter((t) => t.dataset.trecho.split(' ').includes(String(n)));

  function enfileirar(id, tarefa) {
    const anterior = filas.get(id) || Promise.resolve();
    const proxima = anterior.catch(() => {}).then(tarefa);
    filas.set(id, proxima);
    proxima.finally(() => { if (filas.get(id) === proxima) filas.delete(id); }).catch(() => {});
    return proxima;
  }

  // --- ligação carga <-> trecho do e-mail
  let destacada = null;
  function ativar(carga, rolar = true, tornarAtual = true) {
    if (!carga) return;
    destacada = carga;
    if (tornarAtual) atual = carga;
    raiz.querySelectorAll('.ativo').forEach((a) => a.classList.remove('ativo'));
    carga.classList.add('ativo');
    const trechos = trechosDe(carga.dataset.n);
    trechos.forEach((t) => t.classList.add('ativo'));
    if (rolar && trechos[0] && !estreito.matches) {
      const caixa = painelEmail.getBoundingClientRect();
      const alvo = trechos[0].getBoundingClientRect();
      if (alvo.top < caixa.top + 30 || alvo.bottom > caixa.bottom) {
        painelEmail.scrollBy({ top: alvo.top - caixa.top - 40, behavior: 'smooth' });
      }
    }
  }

  function mostrarTrechoLocal(carga) {
    const local = carga.querySelector('.trecho-local');
    if (!local) return;
    if (!local.childElementCount) {
      trechosDe(carga.dataset.n).forEach((t) => {
        const copia = t.cloneNode(true);
        copia.removeAttribute('data-trecho');
        copia.querySelectorAll('[tabindex]').forEach((h) => { h.removeAttribute('tabindex'); h.removeAttribute('role'); h.removeAttribute('aria-label'); });
        local.append(copia);
      });
    }
    local.hidden = !local.childElementCount;
  }

  function abrir(carga, aberta = true) {
    const corpo = carga.querySelector('.aberta');
    if (!corpo) return;
    corpo.hidden = !aberta;
    carga.querySelector('.linha-carga').setAttribute('aria-expanded', String(aberta));
    if (aberta && estreito.matches) mostrarTrechoLocal(carga);
    // Ficou pronta enquanto estava aberta: só muda de grupo agora, ao fechar (não pula da mão).
    if (!aberta) {
      const tinhaFoco = carga.contains(document.activeElement);
      moverParaGrupo(carga, carga.dataset.situacao);
      atualizarGrupos();
      if (tinhaFoco) carga.querySelector('.linha-carga').focus({ preventScroll: true });
    }
  }

  function irPara(carga, { focar = true } = {}) {
    const detalhes = carga.closest('details');
    if (detalhes) detalhes.open = true;
    abrir(carga, true);
    ativar(carga, true);
    carga.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    if (focar) carga.querySelector('.linha-carga').focus({ preventScroll: true });
  }

  raiz.addEventListener('mouseover', (ev) => {
    const carga = cargaDe(ev.target);
    if (carga && carga !== destacada) ativar(carga, true, false);
  });
  raiz.addEventListener('focusin', (ev) => {
    const carga = cargaDe(ev.target);
    if (carga && carga !== atual) ativar(carga, true);
  });
  painelEmail.addEventListener('click', (ev) => {
    const trecho = ev.target.closest('[data-trecho]');
    if (!trecho || ev.target.closest('a, summary')) return;
    const carga = porN(trecho.dataset.trecho.split(' ')[0]);
    if (carga) irPara(carga);
  });
  painelEmail.addEventListener('keydown', (ev) => {
    const trecho = ev.target.closest('[data-trecho]');
    if (trecho && (ev.key === 'Enter' || ev.key === ' ')) { ev.preventDefault(); trecho.click(); }
  });

  // --- atualizar uma carga com a resposta do servidor (só textContent)
  const GRUPO = { falta: 'atencao', conferir: 'atencao', duplicada: 'atencao', pronta: 'pronta',
                  cadastrada: 'resolvidas', descartada: 'resolvidas', gravando: 'resolvidas' };

  function moverParaGrupo(carga, situacao) {
    const destino = raiz.querySelector(`[data-grupo="${GRUPO[situacao] || 'atencao'}"]`);
    if (carga.parentElement === destino) return;
    const depois = [...destino.querySelectorAll(':scope > .carga')].find((c) => Number(c.dataset.n) > Number(carga.dataset.n));
    destino.insertBefore(carga, depois || null);
  }

  function atualizarGrupos() {
    ['atencao', 'pronta', 'resolvidas'].forEach((g) => {
      const grupo = raiz.querySelector(`[data-grupo="${g}"]`);
      const n = grupo.querySelectorAll(':scope > .carga').length;
      raiz.querySelector(`[data-grupo-n="${g}"]`).textContent = n;
      if (g === 'resolvidas') grupo.closest('details').hidden = !n;
      else { grupo.hidden = !n; raiz.querySelector(`#g-${g === 'pronta' ? 'prontas' : g}`).hidden = !n; }
    });
  }

  function selo(estado) {
    if (estado === 'ok') return el('span', { class: 'selo ok', text: '✓ ok' });
    if (estado === 'confira') return el('button', { class: 'acao-btn confirmar', type: 'button', 'data-confirmar': true, text: '✓ Confirmar',
      title: 'Manter este valor e marcar como conferido (C confirma todos da carga)' });
    if (estado === 'falta') return el('span', { class: 'selo falta', text: '✕ falta' });
    return null;
  }

  function aplicarPar(tr, par) {
    tr.className = `estado-${par.estado}`;
    tr.dataset.valor = par.valor === null || par.valor === undefined ? '' : par.valor;
    if (par.extra && Object.keys(par.extra).length) tr.dataset.extra = JSON.stringify(par.extra);
    if (par.candidatos && par.candidatos.length) tr.dataset.candidatos = JSON.stringify(par.candidatos);
    else delete tr.dataset.candidatos;  // trocou o remetente: as sugestões antigas não valem mais
    tr.querySelector('[data-texto]').textContent = par.erp || '—';
    const origem = tr.querySelector('.origem');
    origem.className = `origem origem-${par.origem.tipo}`;
    origem.title = par.origem.detalhe || '';
    origem.querySelector('[data-origem-detalhe]').textContent = par.origem.detalhe ? `: ${par.origem.detalhe}` : '';
    origem.querySelector('i').textContent = par.origem.icone;
    origem.querySelector('[data-origem]').textContent = par.origem.rotulo;
    const acao = tr.querySelector('.acoes-campo');
    const editar = acao.querySelector('[data-editar]');
    const limpar = par.limpavel ? el('button', { class: 'acao-btn limpar', type: 'button', 'data-limpar': true, text: '✕ Limpar',
      title: `Deixar ${par.campo.toLowerCase()} em branco no ERP` }) : null;
    acao.replaceChildren(...[selo(par.estado), limpar, editar].filter(Boolean));
    if (par.estado === 'confira' || par.estado === 'falta') {
      const secundarios = tr.closest('tbody.secundarios');
      if (secundarios) { secundarios.previousElementSibling.append(tr); rotuloMais(cargaDe(secundarios)); } // o que pede atenção sobe
    }
  }

  function rotuloMais(carga) {
    const mais = carga.querySelector('[data-mais]');
    const sec = carga.querySelector('tbody.secundarios');
    if (!mais || !sec) return;
    const campos = [...sec.querySelectorAll('.rot-campo')].map((c) => c.textContent);
    mais.hidden = !campos.length;
    mais.textContent = `${sec.hidden ? '▸' : '▾'} Mais ${campos.length} campo${campos.length === 1 ? '' : 's'}: ${campos.join(', ')}`;
  }

  function aplicarVisao(v) {
    const carga = porId(v.id);
    if (!carga) return;
    const tinhaFoco = carga.contains(document.activeElement);
    carga.dataset.situacao = v.situacao;
    const porque = carga.querySelector('[data-c="porque"]');
    if (porque) { porque.hidden = !v.porque; porque.className = `porque s-${v.situacao}-texto`; }
    ['ref', 'destino', 'cidade', 'produto', 'produto_extra', 'peso', 'coleta', 'veiculo', 'porque'].forEach((k) => {
      const alvo = carga.querySelector(`[data-c="${k}"]`);
      if (alvo) alvo.textContent = v[k] || (k === 'ref' || k === 'coleta' ? '—' : '');
    });
    const status = carga.querySelector('[data-c="situacao"]');
    status.className = `status s-${v.situacao}`;
    status.replaceChildren(el('i', { 'aria-hidden': 'true', text: v.icone_situacao }), ` ${v.rotulo_situacao}`);
    const linha = carga.querySelector('.linha-carga');
    linha.setAttribute('aria-label', `Carga ${v.n}, ref. ${v.ref || 'sem referência'}, ${v.destino}, ${v.rotulo_situacao}`);
    raiz.querySelectorAll(`[data-trecho-situacao="${v.id}"]`).forEach((t) => { t.textContent = v.rotulo_situacao.toLowerCase(); });
    trechosDe(v.n).forEach((t) => t.classList.toggle('feito', v.status !== 'pendente'));

    if (v.status !== 'pendente') {
      paraLeitura(carga, v);
      const col = carga.querySelector('.col');
      if (col) col.remove();
      if (!carga.querySelector('.feito')) {
        const feito = v.status === 'descartada'
          ? el('span', { class: 'feito sutil', text: `descartada por ${v.cadastro.usuario || '—'}` })
          : el('span', { class: 'feito', 'data-pc': v.cadastro.codigo || null, 'data-pc-n': v.n, 'data-pc-ref': v.ref || '' },
            'PC ', v.cadastro.codigo
              ? el('button', { type: 'button', class: 'pc-mini mono pc-codigo', 'data-copiar': v.cadastro.codigo,
                title: 'Copiar o número da PC', 'aria-label': `Copiar PC ${v.cadastro.codigo}`, text: String(v.cadastro.codigo) })
              : el('b', { class: 'mono pc-codigo', text: '…' }),
            ` · ${v.cadastro.usuario || ''} `, el('span', { class: 'sutil', text: v.cadastro.quando || '' }));
        if (v.status === 'cadastrada') feito.append(...docPv(v));
        status.before(feito);
      } else if (v.cadastro.codigo && !carga.querySelector('[data-pc]')) {  // estava "gravando…"
        const feito = carga.querySelector('.feito');
        Object.assign(feito.dataset, { pc: v.cadastro.codigo, pcN: v.n, pcRef: v.ref || '' });
        const codigo = feito.querySelector('.pc-codigo');
        if (codigo) codigo.replaceWith(el('button', { type: 'button', class: 'pc-mini mono pc-codigo', 'data-copiar': v.cadastro.codigo,
          title: 'Copiar o número da PC', 'aria-label': `Copiar PC ${v.cadastro.codigo}`, text: String(v.cadastro.codigo) }));
      }
      atualizarPcs(v.cadastro.codigo);
    } else {
      const motivos = carga.querySelector('.motivos');
      motivos.hidden = !v.motivos.length;
      motivos.querySelector('[data-motivos-titulo]').textContent = `${v.motivos.length} ponto${v.motivos.length === 1 ? '' : 's'} para conferir`;
      motivos.querySelector('[data-motivos]').replaceChildren(...v.motivos.map((t) => el('li', { text: t })));
      const parecida = motivos.querySelector('[data-confirmar-chave="parecidas"]');
      if (parecida && v.parecidas_conferidas) parecida.remove();
      v.pares.forEach((par) => {
        const tr = carga.querySelector(`tr[data-par="${par.chave}"]`);
        if (tr && !tr.querySelector('.editor')) aplicarPar(tr, par);
      });
      // Aparece sempre que há campo "confira", mesmo com ref. repetida ou dado faltando na mesma carga.
      carga.querySelector('[data-confirmar-todos]').hidden = !v.pares.some((p) => p.estado === 'confira');
      const botaoCad = carga.querySelector('[data-cadastrar]');
      if (v.situacao === 'falta') {
        botaoCad.setAttribute('aria-disabled', 'true');
        botaoCad.title = 'Falta dado obrigatório: preencha os campos marcados com ✕ falta';
      } else { botaoCad.removeAttribute('aria-disabled'); botaoCad.removeAttribute('title'); }
    }
    // Pendente aberta fica onde está até ser fechada (ver abrir); o resto vai já para o seu grupo.
    const aberta = carga.querySelector('.aberta');
    if (v.status !== 'pendente' || !aberta || aberta.hidden) moverParaGrupo(carga, v.situacao);
    atualizarGrupos();
    if (tinhaFoco && !carga.contains(document.activeElement)) linha.focus({ preventScroll: true });
  }

  // Depois do "PC ...": a PV gravada junto ou o atalho para pôr a placa na tela Veículos.
  function docPv(v) {
    if (v.codigo_pv) {
      return [' · PV ', el('button', { type: 'button', class: 'pc-mini mono', 'data-copiar': v.codigo_pv, title: 'Copiar o número da PV',
        'aria-label': `Copiar PV ${v.codigo_pv}`, text: String(v.codigo_pv) }), ' ', linkOrdemColeta(v.codigo_pv)];
    }
    return [' · ', el('a', { class: 'sem-pv', href: `/veiculos#carga-${v.id}`, text: 'sem PV: informar placa →' })];
  }

  // Cadastrou/descartou agora: a parte aberta vira só consulta (os mesmos campos, sem botões),
  // como a página monta para as cargas já resolvidas.
  function paraLeitura(carga, v) {
    const aberta = carga.querySelector('.aberta');
    const linha = carga.querySelector('.linha-carga');
    if (!aberta || aberta.classList.contains('leitura')) return;
    carga.querySelectorAll('tr.editando').forEach(fecharEditor);
    aberta.querySelectorAll('.rodape-carga, .motivos, .alerta-dup, [data-mais], td.acao, thead th:nth-child(5), [data-bloco-veiculo]').forEach((e) => e.remove());
    aberta.querySelectorAll('tbody.secundarios').forEach((t) => { t.hidden = false; });
    aberta.querySelectorAll('tr[data-par]').forEach((tr) => { tr.className = ''; });
    const titulo = aberta.querySelector('thead th:nth-child(4)');
    if (titulo) titulo.textContent = `${v.status === 'descartada' ? 'Proposta' : 'Foi para o ERP'} · origem`;
    aberta.prepend(el('p', { class: 'leitura-nota', text: v.status === 'descartada' ? 'Como estava quando foi descartada — só consulta. '
      : 'Como foi gravado no ERP — só consulta; para mudar, altere a PC no ERP.' },
      v.status === 'descartada' ? el('button', { class: 'botao peq', type: 'button', 'data-restaurar-carga': v.id, text: 'Voltar para conferência' }) : null));
    aberta.classList.add('leitura');
    aberta.hidden = true;
    linha.setAttribute('aria-expanded', 'false');
  }

  // Quadro "No ERP" com os códigos das PCs cadastradas deste e-mail (clique copia).
  function atualizarPcs(nova) {
    const quadroPcs = raiz.querySelector('[data-pcs-feitas]');
    const feitas = [...raiz.querySelectorAll('[data-pc]')]
      .map((f) => ({ codigo: f.dataset.pc, n: Number(f.dataset.pcN), ref: f.dataset.pcRef }))
      .sort((a, b) => a.n - b.n);
    const vistas = new Set();
    const unicas = feitas.filter((f) => !vistas.has(f.codigo) && vistas.add(f.codigo));
    quadroPcs.hidden = !unicas.length;
    quadroPcs.querySelector('[data-pcs-lista]').replaceChildren(...unicas.map((f) => el('li', {},
      el('button', { class: `pc-copiar${String(nova) === f.codigo ? ' nova' : ''}`, type: 'button', 'data-copiar': f.codigo, title: 'Copiar o código da PC', 'aria-label': `Copiar PC ${f.codigo}` },
        el('span', { class: 'pc-rotulo', text: 'PC' }), ' ', el('b', { class: 'mono', text: f.codigo }), ' ',
        el('span', { class: 'sutil', text: `carga ${f.n}${f.ref ? ` · ref. ${f.ref}` : ''}` }), ' ',
        el('span', { class: 'pc-icone', 'aria-hidden': 'true', text: '⧉' })))));
    const todas = quadroPcs.querySelector('[data-copiar-todas]');
    todas.dataset.copiar = unicas.map((f) => f.codigo).join(', ');
    todas.hidden = unicas.length < 2;
  }

  function aplicarContadores(c) {
    document.querySelectorAll('[data-cont]').forEach((alvo) => {
      if (c[alvo.dataset.cont] !== undefined) alvo.textContent = c[alvo.dataset.cont];
    });
    const dup = document.querySelector('.cont.dup');
    if (dup) dup.hidden = !c.duplicada;
    const botaoProntas = document.getElementById('cadastrar-prontas');
    if (botaoProntas) botaoProntas.disabled = !c.pronta;
    const barra = document.querySelector('.progresso');
    barra.setAttribute('aria-valuenow', c.resolvidas);
    barra.querySelector('i').style.width = c.total ? `${(100 * c.resolvidas) / c.total}%` : '0';
    const valores = new Map(c.tipo_operacao.map((o) => [o.valor, o.cargas.length]));
    raiz.querySelectorAll('[data-tipo-operacao-lote]').forEach((faixa) => {
      const n = valores.get(faixa.dataset.tipoOperacaoLote);
      if (!n) { faixa.remove(); return; }
      faixa.querySelector('span b:last-child').textContent = n;
      faixa.querySelector('button').textContent = `Confirmar ${faixa.dataset.tipoOperacaoLote} nas ${n}`;
    });
  }

  function aplicarResposta(r) {
    if (r.carga) aplicarVisao(r.carga);
    (r.cargas || []).forEach(aplicarVisao);
    if (r.contadores) aplicarContadores(r.contadores);
  }

  // --- ações por carga
  const enviarEdicao = (carga, edicao) => enfileirar(carga.dataset.carga, async () => {
    try {
      const r = await api(`/api/carga/${carga.dataset.carga}`, { json: edicao });
      aplicarResposta(r);
      if (r.aviso) avisar(r.aviso, true);
      return true;
    } catch (erro) { avisar(erro.message, true); return false; }
  });

  const confirmar = (carga, campos) => enfileirar(carga.dataset.carga, async () => {
    try { aplicarResposta(await api(`/api/carga/${carga.dataset.carga}/confirmar`, { json: { campos } })); }
    catch (erro) { avisar(erro.message, true); }
  });

  // Confirmou tudo e a carga ficou pronta: fecha e passa para a próxima que pede decisão.
  async function confirmarTudo(carga) {
    await confirmar(carga, 'todos');
    if (carga.dataset.situacao !== 'pronta') return;
    abrir(carga, false);
    const pendentes = [...raiz.querySelectorAll('[data-grupo="atencao"] > .carga:not([data-situacao="pronta"])')];
    const proxima = pendentes.find((c) => Number(c.dataset.n) > Number(carga.dataset.n)) || pendentes[0];
    if (proxima) irPara(proxima);
  }

  // Editor ainda aberto (digitou e não salvou): salva antes, na mesma fila da carga.
  function salvarEditorAberto(carga) {
    const tr = carga.querySelector('tr.editando');
    if (!tr) return;
    const salvar = tr.querySelector('.editor .botao.primario');
    if (salvar) salvar.click(); else fecharEditor(tr);
  }

  function cadastrar(carga, { lote = false, titulo } = {}) {
    salvarEditorAberto(carga);
    return enfileirar(carga.dataset.carga, async () => {
      const botao = carga.querySelector('[data-cadastrar]');
      const aceitar = carga.querySelector('[data-aceitar]');
      if (aceitar && !aceitar.checked) {
        avisar('A referência já existe no ERP: confira e marque "É outra carga" para cadastrar mesmo assim.', true);
        aceitar.focus();
        return false;
      }
      const corpo = { aceitar_duplicadas: aceitar ? aceitar.value.split(',').map(Number) : [] };
      const textoBotao = botao ? [...botao.childNodes] : [];
      if (botao) { botao.disabled = true; botao.textContent = 'Gravando…'; }
      try {
        const r = await api(`/api/carga/${carga.dataset.carga}/cadastrar`, { json: corpo });
        if (r.simulacao) {
          mostrarSimulacao(r, titulo || `Carga ${carga.dataset.n}`, lote);
          aplicarResposta(r);
          return true;
        }
        aplicarResposta(r);
        pcGravada(r.codigo, r.codigo_pv);
        if (!lote) avisar(r.codigo_pv ? `PC ${r.codigo} e PV ${r.codigo_pv} cadastradas no ERP${r.whatsapp ? '; WhatsApp na fila' : ''}.`
          : `PC ${r.codigo} cadastrada no ERP.`);
        return true;
      } catch (erro) {
        avisar(erro.message, true);
        if (erro.dados && erro.dados.carga) aplicarResposta(erro.dados);
        return false;
      } finally {
        if (botao && botao.isConnected) { botao.disabled = false; botao.replaceChildren(...textoBotao); }
      }
    });
  }

  async function descartar(carga) {
    const temDup = carga.querySelector('.alerta-dup');
    if (!confirm(temDup ? 'Descartar: esta carga já está no ERP e não será cadastrada de novo?' : 'Descartar esta carga? Ela não será cadastrada.')) return;
    await enfileirar(carga.dataset.carga, async () => {
      try { aplicarResposta(await api(`/api/carga/${carga.dataset.carga}/descartar`, { json: { motivo: temDup ? 'referência já no ERP' : '' } })); }
      catch (erro) { avisar(erro.message, true); }
    });
  }

  function proximaComAcao(depoisDe) {
    const lista = [...raiz.querySelectorAll('[data-grupo="atencao"] > .carga, [data-grupo="pronta"] > .carga')];
    return lista.find((c) => Number(c.dataset.n) > Number(depoisDe.dataset.n)) || lista[0] || null;
  }

  // --- edição de um campo (abre no lugar do valor; Enter salva, Esc cancela)
  let frotas = null;
  const carregarFrotas = () => (frotas = frotas || api('/api/frotas').catch((erro) => { frotas = null; throw erro; }));

  function edicaoDe(tr, valores) {
    const chave = tr.dataset.par;
    const item = chave.match(/^i(\d+)\.(\w+)$/);
    if (item) {
      const itens = [];
      itens[Number(item[1])] = item[2] === 'carga' ? valores : { [item[2]]: valores };
      for (let i = 0; i < itens.length; i += 1) if (!itens[i]) itens[i] = {};
      return { itens };
    }
    if (chave === 'coleta' || chave === 'entrega') return { [`${chave}_data`]: valores.data, [`${chave}_hora`]: valores.hora };
    if (chave === 'observacoes') return { observacoes: valores };
    return { [chave]: valores };
  }

  function fecharEditor(tr) {
    const editor = tr.querySelector('.editor');
    if (editor) editor.remove();
    tr.querySelector('[data-texto]').hidden = false;
    tr.classList.remove('editando');
  }

  async function salvarEditor(tr, valores, mesmoValor = false) {
    const carga = cargaDe(tr);
    fecharEditor(tr);
    if (mesmoValor) { if (tr.querySelector('[data-confirmar]')) await confirmar(carga, [tr.dataset.par]); }
    else await enviarEdicao(carga, edicaoDe(tr, valores));
    const editar = tr.querySelector('[data-editar]');
    if (editar && !carga.contains(document.activeElement)) editar.focus({ preventScroll: true });
  }

  function editorBusca(tr, tipo) {
    // Terminal é opcional: a primeira opção é ficar sem (o código vem da busca de clientes).
    const semTerminal = tipo === 'terminal' ? [{ valor: '', rotulo: '— Sem terminal (deixar em branco)' }] : [];
    const candidatos = semTerminal.concat(JSON.parse(tr.dataset.candidatos || '[]'));
    const input = el('input', { type: 'text', autocomplete: 'off',
      placeholder: semTerminal.length ? 'Digite para buscar · vazio + Enter: sem terminal' : 'Digite para buscar no ERP…',
      role: 'combobox', 'aria-expanded': 'false', 'aria-autocomplete': 'list', 'aria-label': `Buscar ${tr.querySelector('.rot-campo').textContent}` });
    const lista = el('ul', { class: 'opcoes', role: 'listbox', hidden: true });
    let itens = [], ativa = -1, espera, controle;
    function mostrar(opcoes, info) {
      itens = opcoes; ativa = -1;
      lista.replaceChildren();
      if (info) lista.append(el('li', { class: 'info', text: info }));
      opcoes.forEach((op, i) => {
        const li = el('li', { role: 'option', id: `op-${tr.dataset.par}-${i}`, text: op.rotulo });
        li.addEventListener('mousedown', (ev) => { ev.preventDefault(); escolher(i); });
        lista.append(li);
      });
      lista.hidden = !lista.children.length;
      input.setAttribute('aria-expanded', String(!lista.hidden));
    }
    function escolher(i) {
      const op = itens[i];
      const mesmo = String(op.valor) === String(tr.dataset.valor);
      if (op.valor === '') { salvarEditor(tr, { valor: null, rotulo: '' }, mesmo); return; }
      salvarEditor(tr, { valor: op.valor, rotulo: op.rotulo.replace(/ \(\d+x\)$/, '') }, mesmo);
    }
    input.addEventListener('input', () => {
      clearTimeout(espera);
      if (controle) controle.abort();
      const termo = input.value.trim();
      if (termo.length < 2) { mostrar(candidatos, candidatos.length ? 'Sugestões pelo histórico:' : ''); return; }
      espera = setTimeout(async () => {
        controle = new AbortController();
        try {
          const opcoes = await api(`/api/buscar/${tipo === 'terminal' ? 'cliente' : tipo}?q=${encodeURIComponent(termo)}`, { signal: controle.signal });
          mostrar(semTerminal.concat(opcoes), opcoes.length ? '' : 'Nada encontrado');
        } catch (erro) { if (erro.name !== 'AbortError') mostrar([], 'Falha na busca'); }
      }, 300);
    });
    input.addEventListener('keydown', (ev) => {
      const lis = [...lista.querySelectorAll('li:not(.info)')];
      if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
        ev.preventDefault();
        if (!lis.length) return;
        ativa = (ativa + (ev.key === 'ArrowDown' ? 1 : -1) + lis.length) % lis.length;
        lis.forEach((li, i) => li.classList.toggle('ativa', i === ativa));
        input.setAttribute('aria-activedescendant', lis[ativa].id);
        lis[ativa].scrollIntoView({ block: 'nearest' });
      } else if (ev.key === 'Enter') {
        ev.preventDefault();
        if (ativa >= 0) escolher(ativa);
        else if (semTerminal.length && !input.value.trim()) escolher(0);
        else if (itens.length === 1) escolher(0);
      }
    });
    input.addEventListener('blur', () => setTimeout(() => { if (tr.contains(input) && document.activeElement !== input) fecharEditor(tr); }, 200));
    setTimeout(() => mostrar(candidatos, candidatos.length ? 'Sugestões pelo histórico:' : 'Digite ao menos 2 letras'), 0);
    return [input, lista];
  }

  async function editorSelect(tr, opcoes, vazio) {
    const select = el('select', { 'aria-label': tr.querySelector('.rot-campo').textContent },
      el('option', { value: '', text: vazio }), ...opcoes.map((o) => el('option', { value: o.valor, text: o.rotulo })));
    select.value = tr.dataset.valor;
    select.addEventListener('change', () => {
      const op = opcoes.find((o) => String(o.valor) === select.value);
      salvarEditor(tr, { valor: op ? op.valor : null, rotulo: op ? op.rotulo : '' }, select.value === tr.dataset.valor);
    });
    return [select];
  }

  function editorCampos(tr, campos) {
    const entradas = campos.map((c) => el('input', { type: c.tipo, value: c.valor ?? '', 'aria-label': c.rotulo, placeholder: c.rotulo,
      step: c.step, min: c.min, maxlength: c.max, class: `e-${c.nome}`, 'data-nome': c.nome }));
    const salvar = el('button', { class: 'botao primario peq', type: 'button', text: 'Salvar' });
    const ler = () => {
      const valores = {};
      entradas.forEach((e) => { valores[e.dataset.nome] = e.value; });
      return campos.length === 1 && campos[0].nome === '_' ? valores._ : valores;
    };
    salvar.addEventListener('click', () => salvarEditor(tr, ler()));
    entradas.forEach((e) => e.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); salvar.click(); } }));
    return [...entradas, salvar];
  }

  async function abrirEditor(tr) {
    if (tr.querySelector('.editor')) return;
    raiz.querySelectorAll('tr.editando').forEach(fecharEditor);
    const tipo = tr.dataset.editor;
    const extra = JSON.parse(tr.dataset.extra || '{}');
    let partes;
    try {
      if (tipo.startsWith('busca:')) partes = editorBusca(tr, tipo.slice(6));
      else if (tipo === 'frota') partes = await editorSelect(tr, await carregarFrotas(), '— não informado —');
      else if (tipo === 'tipo_operacao') partes = await editorSelect(tr, dados.tipo_operacao.map((v) => ({ valor: v, rotulo: v })), '— em branco —');
      else if (tipo === 'data') partes = editorCampos(tr, [{ nome: 'data', tipo: 'date', valor: extra.data, rotulo: 'Data' },
        { nome: 'hora', tipo: 'time', valor: extra.hora, rotulo: 'Hora' }]);
      else if (tipo === 'carga') partes = editorCampos(tr, [{ nome: 'peso_bruto', tipo: 'number', valor: extra.peso_bruto, rotulo: 'Peso (kg)', step: '0.001', min: '0' },
        { nome: 'qtd_volumes', tipo: 'number', valor: extra.qtd_volumes, rotulo: 'Volumes', step: '1', min: '0' },
        { nome: 'especie_volume', tipo: 'text', valor: extra.especie_volume, rotulo: 'Espécie', max: '20' }]);
      else partes = editorCampos(tr, [{ nome: '_', tipo: 'text', valor: tr.dataset.valor, rotulo: tr.querySelector('.rot-campo').textContent, max: String(extra.max || 240) }]);
    } catch (erro) { avisar(erro.message, true); return; }
    const editor = el('div', { class: `editor editor-${tipo.split(':')[0]}` }, ...partes);
    editor.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); fecharEditor(tr); tr.querySelector('[data-editar]').focus(); }
    });
    tr.querySelector('[data-texto]').hidden = true;
    tr.classList.add('editando');
    tr.querySelector('.erp-v').append(editor);
    partes[0].focus();
  }

  // --- cliques (delegação: um listener para a tela toda)
  raiz.addEventListener('click', (ev) => {
    const alvo = ev.target;
    const carga = cargaDe(alvo);
    const restaurar = alvo.closest('[data-restaurar-carga]');
    if (restaurar) {
      restaurar.disabled = true;
      api(`/api/carga/${restaurar.dataset.restaurarCarga}/restaurar`, { json: {} })
        .then(() => { location.hash = `carga-${restaurar.dataset.restaurarCarga}`; location.reload(); })
        .catch((erro) => { avisar(erro.message, true); restaurar.disabled = false; });
      return;
    }
    if (alvo.closest('.linha-carga') && carga) {
      const corpo = carga.querySelector('.aberta');
      if (corpo) abrir(carga, corpo.hidden);
      ativar(carga, true);
      return;
    }
    const tr = alvo.closest('tr[data-par]');
    if (alvo.closest('[data-confirmar]') && tr) { confirmar(carga, [tr.dataset.par]); return; }
    if (alvo.closest('[data-editar]') && tr) { abrirEditor(tr); return; }
    if (alvo.closest('[data-limpar]') && tr) { salvarEditor(tr, { valor: null, rotulo: '' }); return; }
    if (alvo.closest('[data-confirmar-chave]')) { confirmar(carga, [alvo.closest('[data-confirmar-chave]').dataset.confirmarChave]); return; }
    if (alvo.closest('[data-confirmar-todos]')) { confirmarTudo(carga); return; }
    if (alvo.closest('[data-cadastrar]')) {
      cadastrar(carga).then((ok) => { if (ok && carga.dataset.situacao === 'cadastrada') { const p = proximaComAcao(carga); if (p) irPara(p); } });
      return;
    }
    if (alvo.closest('[data-descartar]')) { descartar(carga); return; }
    const mais = alvo.closest('[data-mais]');
    if (mais) {
      const sec = carga.querySelector('tbody.secundarios');
      sec.hidden = !sec.hidden;
      mais.setAttribute('aria-expanded', String(!sec.hidden));
      rotuloMais(carga);
      return;
    }
    const lote = alvo.closest('[data-confirmar-tipo-operacao]');
    if (lote) {
      lote.disabled = true;
      api(`/api/mensagem/${dados.mensagem}/confirmar-tipo-operacao`, { json: { valor: lote.dataset.confirmarTipoOperacao } })
        .then((r) => { aplicarResposta(r); avisar(`TIPO_OPERACAO confirmado em ${r.cargas.length} cargas.`); })
        .catch((erro) => { avisar(erro.message, true); lote.disabled = false; });
    }
  });
  raiz.addEventListener('keydown', (ev) => {
    const linha = ev.target.closest('.linha-carga');
    if (linha && ev.target === linha && (ev.key === 'Enter' || ev.key === ' ') && !ev.ctrlKey) { ev.preventDefault(); linha.click(); }
  });

  // --- cadastro em lote (só as prontas), com a lista das cargas
  const botaoProntas = document.getElementById('cadastrar-prontas');
  const dialogoLote = document.getElementById('confirmar-lote');
  if (botaoProntas) {
    const cargasProntas = () => [...raiz.querySelectorAll('.carga[data-situacao="pronta"]')]
      .sort((a, b) => Number(a.dataset.n) - Number(b.dataset.n));
    botaoProntas.addEventListener('click', () => {
      const prontas = cargasProntas();
      if (!prontas.length) return;
      dialogoLote.querySelector('[data-lote-n]').textContent = prontas.length;
      dialogoLote.querySelector('[data-lote-lista]').replaceChildren(...prontas.map((c) => {
        const t = (k) => (c.querySelector(`[data-c="${k}"]`) || {}).textContent || '';
        const cor = [...c.classList].find((k) => k.startsWith('cor-')) || '';
        return el('li', {}, el('span', { class: `n ${cor}`, text: c.dataset.n }), ' ', el('b', { class: 'mono', text: t('ref') }),
          ` · ${t('destino')} (${t('cidade')}) · ${t('produto')} · `, el('span', { class: 'num', text: t('peso') }),
          ` · coleta ${t('coleta')}`);
      }));
      dialogoLote.showModal();
      dialogoLote.querySelector('[data-lote-ok]').focus();
    });
    dialogoLote.querySelector('[data-fechar]').addEventListener('click', () => dialogoLote.close());
    dialogoLote.querySelector('[data-lote-ok]').addEventListener('click', async () => {
      dialogoLote.close();
      const prontas = cargasProntas();
      botaoProntas.disabled = true;
      let feitas = 0;
      for (const carga of prontas) {
        const ref = (carga.querySelector('[data-c="ref"]') || {}).textContent;
        if (!(await cadastrar(carga, { lote: feitas > 0, titulo: `Carga ${carga.dataset.n} · ref. ${ref}` }))) break;
        feitas += 1;
      }
      if (feitas && !document.getElementById('simulacao').hidden) avisar(`Simulação de ${feitas} carga(s) no painel ao lado.`);
      else if (feitas) avisar(`${feitas} programação(ões) cadastrada(s) no ERP.`);
      botaoProntas.disabled = !cargasProntas().length;
    });
  }

  // --- atalhos de teclado
  const dialogoAtalhos = document.getElementById('lista-atalhos');
  const botaoAtalhos = document.querySelector('[data-atalhos]');  // só existe quando o e-mail tem cargas
  if (botaoAtalhos) botaoAtalhos.addEventListener('click', () => dialogoAtalhos.showModal());
  dialogoAtalhos.querySelector('[data-fechar]').addEventListener('click', () => dialogoAtalhos.close());

  const linhasVisiveis = () => [...raiz.querySelectorAll('.linha-carga')].filter((l) => l.offsetParent !== null);
  document.addEventListener('keydown', (ev) => {
    if (ev.defaultPrevented || document.querySelector('dialog[open]')) return;
    if (ev.key === 'Escape' && fecharSimulacao()) { ev.preventDefault(); return; }
    const carga = cargaDe(document.activeElement) || atual;
    if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) {
      const botao = carga && carga.querySelector('.aberta:not([hidden]) [data-cadastrar]');
      if (botao) { ev.preventDefault(); botao.click(); }
      return;
    }
    if (digitando(ev.target) || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    const tecla = ev.key.toLowerCase();
    if (tecla === 'j' || tecla === 'k') {
      const linhas = linhasVisiveis();
      if (!linhas.length) return;
      const agora = carga ? linhas.indexOf(carga.querySelector('.linha-carga')) : -1;
      const prox = linhas[Math.min(linhas.length - 1, Math.max(0, agora + (tecla === 'j' ? 1 : -1)))] || linhas[0];
      ev.preventDefault();
      prox.focus();
      prox.scrollIntoView({ block: 'nearest' });
    } else if (tecla === 'c' && carga && carga.querySelector('.aberta:not([hidden]) [data-confirmar]')) {
      ev.preventDefault(); confirmarTudo(carga);
    } else if (tecla === 'e' && carga) {
      ev.preventDefault();
      if (estreito.matches) { abrir(carga, true); mostrarTrechoLocal(carga); } else ativar(carga, true);
    } else if (ev.key === '?') {
      ev.preventDefault(); dialogoAtalhos.showModal();
    }
  });

  // --- e-mail inteiro
  document.querySelectorAll('[data-reprocessar]').forEach((botao) => botao.addEventListener('click', async () => {
    const sel = document.getElementById('remetente-reprocessar');
    botao.disabled = true; botao.textContent = 'Lendo…';
    try { await api(`/api/mensagem/${botao.dataset.reprocessar}/reprocessar`, { json: { remetente_id: sel && sel.value } }); location.reload(); }
    catch (erro) { avisar(erro.message, true); botao.disabled = false; botao.textContent = 'Ler de novo'; }
  }));
  document.querySelectorAll('[data-restaurar-mensagem]').forEach((botao) => botao.addEventListener('click', async () => {
    botao.disabled = true;
    try { await api(`/api/mensagem/${botao.dataset.restaurarMensagem}/restaurar`, { json: {} }); location.reload(); }
    catch (erro) { avisar(erro.message, true); botao.disabled = false; }
  }));
  document.querySelectorAll('[data-descartar-mensagem]').forEach((botao) => botao.addEventListener('click', async () => {
    if (!confirm('Marcar este e-mail como "não é programação"? As cargas pendentes serão descartadas.')) return;
    try { await api(`/api/mensagem/${botao.dataset.descartarMensagem}/descartar`, { json: {} }); window.location.href = '/'; }
    catch (erro) { avisar(erro.message, true); }
  }));

  // Enquanto a IA lê, pergunta só a situação (JSON pequeno) e recarrega uma vez quando terminar.
  if (dados.status === 'nova') {
    const vigia = setInterval(async () => {
      try {
        const r = await api(`/api/mensagem/${dados.mensagem}/contadores`);
        if (r.status !== 'nova') { clearInterval(vigia); location.reload(); }
      } catch (_) { /* tenta de novo */ }
    }, 3000);
  }

  // --- veículo da PV em cada carga pendente (os mesmos campos da tela Veículos)
  const veiculos = JSON.parse((document.getElementById('dados-veiculos-msg') || {}).textContent || '{}');
  const ctxVeiculo = {
    linha: (id) => veiculos[id],
    redesenhar: (id) => desenharVeiculo(id),
    salvar: (id, pedido) => enfileirar(String(id), async () => {
      const lugar = raiz.querySelector(`[data-bloco-veiculo="${id}"]`);
      if (lugar) lugar.classList.add('ocupado');
      try {
        const r = await api(`/api/carga/${id}/veiculo`, { json: pedido });
        veiculos[id] = r.linha;
        if (r.aviso) avisar(r.aviso, true);
      } catch (erro) { avisar(erro.message, true); }
      desenharVeiculo(id);
    }),
  };
  function desenharVeiculo(id) {
    const lugar = raiz.querySelector(`[data-bloco-veiculo="${id}"]`);
    const l = veiculos[id];
    if (!lugar || !l) return;
    const ativo = document.activeElement;
    const campoFoco = lugar.contains(ativo) ? ativo.dataset.campo : null;
    const [classe] = situacaoVeiculo(l);
    const v = l.veiculo;
    const resumo = !v.placa ? 'Opcional: com a placa, o Cadastrar já grava a PV junto. Sem placa, grava só a PC.'
      : (l.erros.length ? 'Com problema: o Cadastrar não grava nada até corrigir o veículo ou apagar a placa.'
        : `O Cadastrar grava a PC e a PV${v.whatsapp ? ' e manda o WhatsApp ao motorista' : ''}.`);
    const campo = (rotulo, conteudo) => el('div', { class: 'bv-campo' }, el('span', { class: 'rotulo-v', text: rotulo }),
      el('div', { class: 'campo-v' }, conteudo));
    lugar.className = `bloco-veiculo ${v.placa ? classe : ''}`;
    lugar.replaceChildren(
      el('div', { class: 'bv-cab' }, el('b', { text: 'Veículo (PV)' }), el('span', { class: 'sutil', text: resumo })),
      el('div', { class: 'bv-campos' }, campo('Placa · carreta', camposPlaca(l, ctxVeiculo)), campo('Motorista', camposMotorista(l, ctxVeiculo)),
        campo('Saída da PV', camposSaida(l)), campo('WhatsApp', camposWhatsapp(l))),
      ...(avisosVeiculo(l).length ? [el('ul', { class: 'bv-avisos' },
        ...avisosVeiculo(l).map(([tipo, texto]) => el('li', { class: `d-${tipo}`, text: texto })))] : []));
    if (campoFoco) { const alvo = lugar.querySelector(`[data-campo="${campoFoco}"]`); if (alvo) alvo.focus({ preventScroll: true }); }
  }
  Object.keys(veiculos).forEach(desenharVeiculo);
  ligarCamposVeiculo(raiz, ctxVeiculo);

  // Veio de um link para a carga (tela Veículos, ?volta=veiculos#carga-N): abre direto nela.
  const pedida = (window.location.hash.match(/^#carga-(\d+)$/) || [])[1];
  const voltar = document.querySelector('[data-voltar-veiculos]');
  if (voltar && pedida) voltar.href = `/veiculos#carga-${pedida}`;
  const cargaPedida = pedida && porId(pedida);
  // Começa pela carga pedida ou pela primeira que pede decisão.
  const primeira = cargaPedida || raiz.querySelector('[data-grupo="atencao"] > .carga, [data-grupo="pronta"] > .carga');
  if (cargaPedida) setTimeout(() => irPara(cargaPedida), 0);
  else if (primeira) ativar(primeira, false);
  // Tela estreita (sem a coluna do e-mail): o trecho aparece dentro da carga aberta.
  const trechoNaCarga = () => {
    if (!estreito.matches) return;
    raiz.querySelectorAll('.aberta:not([hidden])').forEach((a) => mostrarTrechoLocal(a.closest('.carga')));
  };
  estreito.addEventListener('change', trechoNaCarga);
  trechoNaCarga();
}

// ------------------------------------------------------------------ campos do veículo (tela Veículos e tela do e-mail)
// l = uma linha de tela.linha_veiculo; ctx = { salvar(id, pedido), redesenhar(id), enter(id, campo) }.
// O elemento que tem os campos leva data-vid = id da carga (a linha da tabela ou o bloco na tela do e-mail).
const veiculoEditavel = (l) => l.etapa === 'pendente' || l.etapa === 'pc';
const diaMesIso = (iso) => (iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}` : '');
const quandoIso = (iso) => (iso ? `${diaMesIso(iso)} ${iso.slice(11, 16)}` : '');

function juntar(...filhos) {
  const f = document.createDocumentFragment();
  filhos.filter(Boolean).forEach((x) => f.append(x));
  return f;
}

// Situação da carga para o operador: cor da linha (classe) e o selo com o nome.
function situacaoVeiculo(l) {
  if (l.etapa === 'pendente') {
    if (l.acao === 'cadastrar') return ['l-pronta', 'Pronta'];
    if (l.acao === 'corrigir') return ['l-erro', 'Veículo com problema'];
    if (l.situacao === 'falta') return ['l-erro', 'Falta dado'];
    if (l.situacao === 'duplicada') return ['l-erro', 'Ref. já existe'];
    return ['l-conferir', 'Conferir'];
  }
  if (l.etapa === 'pc') {
    if (l.acao === 'gerar_pv') return ['l-pronta', 'Pronta para a PV'];
    if (l.acao === 'corrigir') return ['l-erro', 'Veículo com problema'];
    return ['l-pcsempv', 'PC sem PV'];
  }
  if (l.etapa === 'pv') return l.pv && l.pv.whatsapp.estado === 'falhou' ? ['l-erro', 'WhatsApp não saiu'] : ['l-feita', 'PV gerada'];
  if (l.etapa === 'gravando') return ['l-feita', 'Gravando…'];
  return ['l-feita', 'PC fechada'];
}

// Motorista escolhido com a placa ainda vazia e sem veículo fixo no ERP: fica aqui (só na tela) até o
// operador informar a placa, e vai junto com ela.
const motoristaSemPlaca = new Map();

// Liga a lista de sugestões do ERP a um campo (placa, carreta, motorista): busca enquanto digita
// (parte da placa, do nome ou o código), setas + Enter ou clique escolhem.
// buscar: tipo de /api/buscar; escolher(op, { teclado }); dica: texto antes de 2 letras; vazio: sem resultado;
// enterLivre: Enter sem opção a escolher segue para quem trata o campo (a placa grava o que foi digitado);
// aoEscape: Escape com a lista fechada.
let comboSeq = 0;
function comboBusca(input, { buscar, escolher, dica, vazio, enterLivre = false, aoEscape = null }) {
  const caixa = el('div', { class: 'combo' });
  const lista = el('ul', { class: 'opcoes', role: 'listbox', id: `opcoes-${++comboSeq}`, hidden: true });
  input.setAttribute('role', 'combobox');
  input.setAttribute('aria-expanded', 'false');
  input.setAttribute('aria-autocomplete', 'list');
  input.setAttribute('aria-controls', lista.id);
  let espera, controle, itens = [], termoItens = null, ativa = -1;
  const fechar = () => { lista.hidden = true; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant'); };
  const pegar = (op, teclado) => { fechar(); itens = []; escolher(op, { teclado }); };
  const mostrar = (opcoes, info, termo = null) => {
    itens = opcoes; termoItens = termo; ativa = -1;
    lista.replaceChildren(...(info ? [el('li', { class: 'info', text: info })] : []),
      ...opcoes.map((op, i) => {
        const li = el('li', { role: 'option', id: `${lista.id}-${i}` }, el('span', { text: op.rotulo }),
          op.detalhe ? el('span', { class: 'sutil', text: ` · ${op.detalhe}` }) : null);
        li.addEventListener('mousedown', (ev) => { ev.preventDefault(); pegar(op, false); });
        return li;
      }));
    lista.hidden = !lista.children.length;
    input.setAttribute('aria-expanded', String(!lista.hidden));
  };
  input.addEventListener('input', () => {
    clearTimeout(espera);
    if (controle) controle.abort();
    const termo = input.value.trim();
    if (termo.length < 2) { mostrar([], dica); return; }
    espera = setTimeout(async () => {
      controle = new AbortController();
      try {
        const opcoes = await api(`/api/buscar/${buscar}?q=${encodeURIComponent(termo)}`, { signal: controle.signal });
        if (document.activeElement === input) mostrar(opcoes, opcoes.length ? '' : vazio, termo);
      } catch (erro) { if (erro.name !== 'AbortError') mostrar([], 'Falha na busca'); }
    }, 250);
  });
  input.addEventListener('keydown', (ev) => {
    const lis = [...lista.querySelectorAll('li:not(.info)')];
    if ((ev.key === 'ArrowDown' || ev.key === 'ArrowUp') && !lista.hidden) {
      ev.preventDefault();
      if (!lis.length) return;
      ativa = (ativa + (ev.key === 'ArrowDown' ? 1 : -1) + lis.length) % lis.length;
      lis.forEach((li, i) => li.classList.toggle('ativa', i === ativa));
      input.setAttribute('aria-activedescendant', lis[ativa].id);
    } else if (ev.key === 'Enter') {
      // Uma opção só vale se for da busca do que está digitado agora (a resposta pode estar atrasada).
      const atual = termoItens === input.value.trim();
      const i = !lista.hidden && ativa >= 0 ? ativa : (atual && itens.length === 1 ? 0 : -1);
      if (i >= 0 || !enterLivre) { ev.preventDefault(); ev.stopPropagation(); }
      if (i >= 0) pegar(itens[i], true);
      else fechar();
    } else if (ev.key === 'Escape') {
      if (!lista.hidden) { ev.preventDefault(); ev.stopPropagation(); fechar(); }
      else if (aoEscape) { ev.preventDefault(); ev.stopPropagation(); aoEscape(); }
    }
  });
  input.addEventListener('blur', () => setTimeout(fechar, 200));
  caixa.append(input, lista);
  return caixa;
}

function focarPlaca(id) {
  const campo = document.querySelector(`[data-vid="${id}"] [data-campo="placa"]`);
  if (campo) campo.focus({ preventScroll: true });
}

// A placa escolhida na lista passa pelo mesmo caminho da digitada (change no campo, ligarCamposVeiculo).
function escolherPlaca(input, l, ctx) {
  return (op, { teclado }) => {
    input.value = op.valor;
    if (teclado && ctx.enter) ctx.enter(l.id, input.dataset.campo);
    input.dispatchEvent(new Event('change', { bubbles: true }));
  };
}

function camposPlaca(l, ctx) {
  if (!veiculoEditavel(l)) {
    return juntar(el('b', { class: 'mono', text: (l.pv && l.pv.placa) || '—' }),
      l.pv && l.pv.placa_carreta ? el('span', { class: 'sutil mono', text: `carreta ${l.pv.placa_carreta}` }) : null);
  }
  const v = l.veiculo;
  const placa = el('input', { type: 'text', class: `placa${v.placa ? (l.erros.length ? ' invalida' : ' valida') : ''}`, value: v.placa || '',
    placeholder: 'placa', maxlength: '40', autocomplete: 'off', spellcheck: 'false', 'data-campo': 'placa',
    title: 'Digite parte da placa ou o nome do motorista e escolha na lista', 'aria-label': `Placa da carga ${l.ref || l.id}` });
  const carreta = v.placa ? el('input', { type: 'text', class: 'placa carreta', value: v.placa_carreta || '', placeholder: 'carreta', maxlength: '8',
    autocomplete: 'off', spellcheck: 'false', 'data-campo': 'placa_carreta', title: 'Placa da carreta (vem do cadastro do veículo); digite parte da placa para buscar',
    'aria-label': `Placa da carreta da carga ${l.ref || l.id}` }) : null;
  return juntar(
    comboBusca(placa, { buscar: 'placa', escolher: escolherPlaca(placa, l, ctx), enterLivre: true,
      dica: 'Parte da placa ou nome do motorista', vazio: 'Nenhum veículo ativo encontrado' }),
    carreta ? comboBusca(carreta, { buscar: 'carreta', escolher: escolherPlaca(carreta, l, ctx), enterLivre: true,
      dica: 'Parte da placa da carreta', vazio: 'Nenhuma carreta ativa com essa placa' }) : null,
    v.placa && v.frota ? el('span', { class: 'sutil', text: v.frota.replace('CAMINHAO ', '') }) : null);
}

function camposMotorista(l, ctx) {
  if (!veiculoEditavel(l)) return juntar(el('span', { text: (l.pv && l.pv.motorista) || '—' }));
  const v = l.veiculo;
  const trocar = el('button', { type: 'button', class: 'link-botao', 'data-trocar-motorista': '', text: 'Trocar' });
  if (!v.placa) {
    const pendente = motoristaSemPlaca.get(l.id);
    if (!pendente) return juntar(comboMotorista(l, ctx));
    return juntar(el('span', { class: 'nome', text: pendente.nome }),
      el('span', { class: 'texto-alerta', text: 'sem veículo fixo: informe a placa' }), trocar);
  }
  if (!v.cod_motorista) return juntar(comboMotorista(l, ctx, true));
  const fixo = v.motorista_fixo && Number(v.motorista_fixo) === Number(v.cod_motorista);
  return juntar(el('span', { class: 'nome', text: v.motorista || `Motorista ${v.cod_motorista}` }),
    el('span', { class: 'sutil', text: [fixo ? 'fixo do veículo' : 'escolhido', v.celular ? `cel. ${v.celular}` : 'sem celular'].join(' · ') }),
    trocar);
}

// Com a placa vazia, escolher o motorista já traz o veículo de que ele é o fixo no ERP; com placa,
// só troca o motorista dela.
function comboMotorista(l, ctx, aberto = false) {
  const semPlaca = !l.veiculo.placa;
  const input = el('input', { type: 'text', autocomplete: 'off', 'data-busca-motorista': '',
    placeholder: semPlaca ? 'Motorista (traz o veículo)' : (aberto ? 'Escolha o motorista…' : 'Buscar motorista…'),
    title: 'Digite parte do nome, o código ou parte da placa do veículo do motorista',
    'aria-label': `Motorista da carga ${l.ref || l.id}` });
  const escolher = (op) => {
    if (!semPlaca) { ctx.salvar(l.id, { cod_motorista: op.valor }); return; }
    if (op.placa) {
      motoristaSemPlaca.delete(l.id);
      ctx.salvar(l.id, { placa: op.placa, cod_motorista: op.valor });
      return;
    }
    motoristaSemPlaca.set(l.id, { cod_motorista: op.valor, nome: op.nome });
    ctx.redesenhar(l.id);
    focarPlaca(l.id);
  };
  const aoEscape = aberto ? null : () => { ctx.redesenhar(l.id); if (semPlaca) focarPlaca(l.id); };
  return comboBusca(input, { buscar: 'motorista', escolher, aoEscape,
    dica: 'Parte do nome, código ou placa', vazio: 'Nenhum motorista ativo encontrado' });
}

function camposSaida(l) {
  if (!veiculoEditavel(l)) return juntar(el('span', { class: 'num', text: l.pv ? quandoIso(l.pv.saida) : '—' }));
  const v = l.veiculo;
  if (!v.placa) return juntar(el('span', { class: 'sutil', text: '—' }));
  const escolhida = v.saida_data && v.saida_hora ? `${v.saida_data}T${v.saida_hora}` : '';
  const coleta = l.coleta.data && l.coleta.hora ? `${l.coleta.data}T${l.coleta.hora}` : '';
  return juntar(el('input', { type: 'datetime-local', value: escolhida || coleta, 'data-campo': 'saida',
    'aria-label': `Saída da PV da carga ${l.ref || l.id}` }),
  el('span', { class: 'sutil', text: escolhida && escolhida !== coleta ? 'diferente da coleta' : 'igual à coleta' }));
}

const ESTADO_WPP = { enviado: 'verde', fila: 'amarelo', falhou: 'vermelho', sem_ok: 'cinza', cancelado: 'cinza' };
function camposWhatsapp(l) {
  if (l.etapa === 'pv' && l.pv) {
    return juntar(el('span', { class: `chip ${ESTADO_WPP[l.pv.whatsapp.estado] || 'cinza'}`, text: l.pv.whatsapp.estado === 'sem_ok' ? 'Não enviado' : l.pv.whatsapp.texto }),
      l.acao === 'whatsapp' ? el('button', { type: 'button', class: 'botao peq', 'data-acao': 'whatsapp', text: 'Enviar WhatsApp' }) : null);
  }
  if (!veiculoEditavel(l)) return juntar(el('span', { class: 'sutil', text: '—' }));
  const v = l.veiculo;
  const motivo = !v.placa ? 'Informe a placa' : (l.erros.length ? 'Corrija o veículo antes' : l.erros_whatsapp.join(' '));
  const caixa = el('input', { type: 'checkbox', 'data-campo': 'whatsapp', 'aria-label': `Enviar WhatsApp ao motorista da carga ${l.ref || l.id}` });
  caixa.checked = Boolean(v.whatsapp);
  caixa.disabled = Boolean(motivo) && !v.whatsapp;
  return juntar(
    el('label', { class: 'wpp', title: motivo || 'Marca o AVISO_WPP = OK: o bot manda a programação ao motorista e ao operacional' }, caixa, ' Enviar'),
    l.beta && v.placa ? el('span', { class: 'chip vermelho mini', title: 'O envio também manda o pedido de vale-pedágio por e-mail para a Beta', text: '+ vale-pedágio' }) : null,
    motivo && v.placa && !l.erros.length ? el('span', { class: 'sutil', text: 'bloqueado' }) : null);
}

function avisosVeiculo(l) {
  const itens = [...l.erros.map((t) => ['erro', t]),
    ...(l.veiculo.placa && !l.erros.length ? l.erros_whatsapp.map((t) => ['wpp', `WhatsApp: ${t}`]) : []),
    ...l.avisos.map((t) => ['aviso', t])];
  return itens;
}

// Eventos dos campos (delegação no elemento que contém as linhas/blocos).
function ligarCamposVeiculo(raiz, ctx) {
  const idDe = (alvo) => { const dono = alvo.closest('[data-vid]'); return dono && raiz.contains(dono) ? Number(dono.dataset.vid) : null; };
  raiz.addEventListener('change', (ev) => {
    const campo = ev.target.dataset.campo;
    const id = idDe(ev.target);
    if (!campo || id === null) return;
    if (campo === 'whatsapp') ctx.salvar(id, { whatsapp: ev.target.checked });
    else if (campo === 'saida') ctx.salvar(id, { saida: ev.target.value });
    else {
      const valor = ev.target.value.trim().toUpperCase();
      // Nome de motorista digitado na placa e não escolhido na lista: não é placa, volta ao que estava.
      if (valor && (/\s/.test(valor) || !/\d/.test(valor))) { if (!ev.target.matches(':focus')) ctx.redesenhar(id); return; }
      const pedido = { [campo]: valor };
      const pendente = campo === 'placa' && valor && motoristaSemPlaca.get(id);
      if (pendente) { pedido.cod_motorista = pendente.cod_motorista; motoristaSemPlaca.delete(id); }
      ctx.salvar(id, pedido);
    }
  });
  raiz.addEventListener('input', (ev) => {
    if (['placa', 'placa_carreta'].includes(ev.target.dataset.campo)) ev.target.value = ev.target.value.toUpperCase();
  });
  raiz.addEventListener('keydown', (ev) => {
    // Enter grava a placa sem esperar sair do campo
    if (ev.key === 'Enter' && ['placa', 'placa_carreta'].includes(ev.target.dataset.campo)) {
      ev.preventDefault();
      ev.stopPropagation();
      if (ctx.enter) ctx.enter(idDe(ev.target), ev.target.dataset.campo);
      ev.target.dispatchEvent(new Event('change', { bubbles: true }));
    }
  });
  raiz.addEventListener('click', (ev) => {
    if (!ev.target.closest('[data-trocar-motorista]')) return;
    const id = idDe(ev.target);
    const l = ctx.linha(id);
    const lugar = ev.target.closest('.campo-v, td');
    if (!l || !lugar) return;
    lugar.replaceChildren(comboMotorista(l, ctx));
    lugar.querySelector('input').focus();
  });
}

// ------------------------------------------------------------------ tela Veículos (placa, motorista, PV)
// Cabeçalho de cada dia de coleta (telas Veículos e Encaixe).
function rotuloDia(dia) {
  if (!dia) return 'Sem data de coleta';
  const d = new Date(`${dia}T12:00:00`);
  const hoje = new Date(); hoje.setHours(12, 0, 0, 0);
  const dif = Math.round((d - hoje) / 86400000);
  const semana = `${['Dom', 'Seg', 'Ter', 'Qua', 'Qui', 'Sex', 'Sáb'][d.getDay()]} ${diaMesIso(dia)}`;
  const perto = { '-1': 'Ontem', 0: 'Hoje', 1: 'Amanhã' }[dif];
  return perto ? `${perto} · ${semana}` : semana;
}

function iniciarVeiculos() {
  const dados = JSON.parse(document.getElementById('dados-veiculos').textContent);
  document.getElementById('simulacao').querySelector('[data-fechar-simulacao]').addEventListener('click', fecharSimulacao);
  document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && !document.querySelector('dialog[open]')) fecharSimulacao(); });
  const corpo = document.querySelector('[data-linhas]');
  const nota = document.querySelector('[data-nota-veiculos]');
  const vazio = document.querySelector('[data-vazio-veiculos]');
  const busca = document.querySelector('[data-busca-veiculos]');
  const botaoLote = document.querySelector('[data-cadastrar-lote]');
  const dialogoLote = document.getElementById('confirmar-lote-veiculos');
  const estado = { linhas: [], filtro: 'todas', carregado: false, erpOk: true, ocupadas: new Set(), de: '', ate: '',
                   realce: null, enter: null };
  const semAcento = (t) => String(t ?? '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
  const pronta = (l) => l.acao === 'cadastrar' || l.acao === 'gerar_pv';
  const pedida = Number((window.location.hash.match(/^#carga-(\d+)$/) || [])[1]) || null;  // vinda da tela do e-mail
  const FILTROS = {
    todas: () => true,
    confirmadas: pronta,  // conferidas, esperando o Cadastrar (PC + PV, só a PC) ou o Gerar PV
    semplaca: (l) => l.grupos.includes('semplaca'),
    complaca: (l) => l.grupos.includes('complaca'),
    pcsempv: (l) => l.etapa === 'pc',
    pv: (l) => l.etapa === 'pv',
    atencao: (l) => l.grupos.includes('atencao'),
    prontas: (l) => pronta(l) && Boolean(l.veiculo.placa),
    sopc: (l) => l.acao === 'cadastrar' && !l.veiculo.placa,
  };
  const linkEmail = (l) => `/mensagem/${l.mensagem_id}?volta=veiculos#carga-${l.id}`;

  document.querySelector('[data-periodo-veiculos] select').addEventListener('change', (ev) => ev.target.form.submit());

  // ---- montagem das linhas (texto do e-mail só por textContent)
  function chipPv(l) {
    if (!l.pv) return null;
    return el('span', { class: 'pv-chip', title: l.pv_daqui ? 'PV gerada por este sistema' : 'PV feita no ERP' },
      'PV ', el('button', { type: 'button', class: 'pc-mini mono', 'data-copiar': l.pv.codigo, title: 'Copiar o número da PV',
        'aria-label': `Copiar PV ${l.pv.codigo}`, text: String(l.pv.codigo) }), l.pv_daqui ? null : el('span', { class: 'sutil', text: ' (ERP)' }),
      ' ', linkOrdemColeta(l.pv.codigo));
  }

  function celulaCarga(l) {
    const pc = l.pc ? el('span', { class: 'pc-chip' }, 'PC ', el('button', { type: 'button', class: 'pc-mini mono', 'data-copiar': l.pc,
      title: 'Copiar o número da PC', 'aria-label': `Copiar PC ${l.pc}`, text: String(l.pc) })) : null;
    return el('td', { class: 'c-carga' },
      el('a', { href: linkEmail(l), class: 'cliente', text: l.cliente || '—', title: `Abrir o e-mail: ${l.assunto}` }),
      el('span', { class: 'ref' }, el('span', { class: 'mono', text: l.ref || 'sem ref.' }),
        l.de > 1 ? el('span', { class: 'sutil', text: ` · ${l.n}/${l.de}` }) : null),
      (pc || l.pv) ? el('span', { class: 'docs' }, pc, ' ', chipPv(l)) : null,
      l.fora_periodo ? el('span', { class: 'texto-alerta', text: 'PC de antes do período, ainda sem PV' }) : null);
  }

  function celulaAcao(l) {
    const [classe, rotulo] = situacaoVeiculo(l);
    const td = el('td', { class: 'c-acao' }, el('span', { class: `selo-situacao ${classe}`, text: rotulo }));
    if (pronta(l)) {
      td.append(el('button', { type: 'button', class: 'botao primario peq', 'data-acao': l.acao,
        text: l.acao === 'gerar_pv' ? 'Gerar PV' : 'Cadastrar' }), el('span', { class: 'sutil', text: l.acao_texto }));
    } else if (l.acao === 'conferir') {
      td.append(el('a', { class: 'botao peq', href: linkEmail(l), text: 'Conferir no e-mail' }));
    } else if (l.acao === 'aguardando') {
      td.append(el('span', { class: 'sutil', text: 'Informe a placa para gerar a PV' }));
    } else if (l.acao === 'nenhuma') {  // PV gerada, PC fechada, gravando: o texto diz o que fazer
      td.append(el('span', { class: 'sutil', text: l.acao_texto }));
    }  // corrigir: o selo e a lista abaixo da linha já dizem o problema; whatsapp: o botão está na coluna WhatsApp
    const alvo = alvoNoMapa(l);
    if (alvo) td.append(linkMapa(dados.consulta, alvo));
    return td;
  }

  // "Ver no mapa": carga ainda sem PV abre a carga (ranking ou próximo passo); com PV, o veículo. Pickup não está no mapa.
  const pickups = new Set(dados.pickups || []);
  function alvoNoMapa(l) {
    if (pickups.has(Number(l.cod_frota))) return null;
    if (l.etapa === 'pendente' || l.etapa === 'pc') return { carga: l.id };
    const placa = (l.pv && l.pv.placa) || l.veiculo.placa;
    return placa ? { placa } : null;
  }

  const ctx = {
    linha: (id) => estado.linhas.find((x) => x.id === Number(id)),
    salvar: (id, pedido) => salvar(id, pedido),
    redesenhar: (id) => redesenhar(id),
    enter: (id, campo) => { estado.enter = { id, campo }; },
  };
  const td = (classe, conteudo) => el('td', { class: classe }, conteudo);

  function linhasDe(l) {
    const [classe] = situacaoVeiculo(l);
    const tr = el('tr', { class: `linha-veiculo ${classe}${estado.ocupadas.has(l.id) ? ' ocupada' : ''}${estado.realce === l.id ? ' realce' : ''}`,
      'data-id': l.id, 'data-vid': l.id, id: `carga-${l.id}` },
      celulaCarga(l),
      el('td', { class: 'c-dest' }, el('b', { text: l.destino }), el('span', { class: 'sutil', text: [l.cidade, l.peso].filter(Boolean).join(' · ') })),
      el('td', { class: 'c-col' }, el('span', { class: 'num', text: l.coleta.texto }),
        l.coleta.data && !l.coleta.hora ? el('span', { class: 'texto-alerta', text: 'sem hora' })
          : l.coleta.hora && l.coleta.hora.startsWith('00:00') ? el('span', { class: 'texto-alerta', text: '00:00 não pode' }) : null),
      el('td', { class: 'c-ped', text: l.pedido || '—' }),
      td('c-placa', camposPlaca(l, ctx)), td('c-mot', camposMotorista(l, ctx)), td('c-saida', camposSaida(l)),
      td('c-wpp', camposWhatsapp(l)), celulaAcao(l));
    const itens = avisosVeiculo(l);
    if (l.acao === 'conferir' && l.porque) itens.unshift(['aviso', l.porque]);
    if (!itens.length) return [tr];
    tr.classList.add('com-detalhe');
    const detalhe = el('tr', { class: `detalhe ${classe}`, 'data-detalhe': l.id },
      el('td', { colspan: 9 }, el('ul', {}, ...itens.map(([tipo, texto]) => el('li', { class: `d-${tipo}`, text: texto })))));
    return [tr, detalhe];
  }

  function visiveis() {
    const termos = semAcento(busca.value).split(/\s+/).filter(Boolean);
    return estado.linhas.filter((l) => FILTROS[estado.filtro](l) && termos.every((t) => l.busca.includes(t)));
  }

  function desenhar() {
    const foco = lembrarFoco();
    const lista = visiveis();
    const linhas = [];
    let dia = null;
    lista.forEach((l) => {
      if (l.coleta.data !== dia || !linhas.length) {
        dia = l.coleta.data;
        const n = lista.filter((x) => x.coleta.data === dia).length;
        linhas.push(el('tr', { class: 'dia' }, el('th', { colspan: 9, scope: 'rowgroup' }, `${rotuloDia(dia)} `,
          el('span', { class: 'sutil', text: `· ${n} carga${n === 1 ? '' : 's'}` }))));
      }
      linhas.push(...linhasDe(l));
    });
    corpo.replaceChildren(...linhas);
    vazio.hidden = lista.length > 0;
    vazio.textContent = estado.linhas.length ? 'Nada com esse filtro.' : 'Nenhuma carga no período.';
    resumir();
    devolverFoco(foco);
  }

  function resumir() {
    const conta = (f) => estado.linhas.filter(f).length;
    const r = {
      pc_pv: conta(FILTROS.prontas), so_pc: conta(FILTROS.sopc), atencao: conta(FILTROS.atencao),
      pc_sem_pv: conta(FILTROS.pcsempv), pv: conta(FILTROS.pv),
    };
    Object.entries(r).forEach(([k, v]) => { document.querySelector(`[data-r="${k}"]`).textContent = v; });
    const enviados = conta((l) => l.pv && l.pv.whatsapp.estado === 'enviado');
    const falhas = conta((l) => l.pv && l.pv.whatsapp.estado === 'falhou');
    document.querySelector('[data-r-texto="pv"]').textContent = `PVs · ${enviados} WhatsApp enviado${enviados === 1 ? '' : 's'}${falhas ? ` · ${falhas} não saiu` : ''}`;
    Object.keys(FILTROS).forEach((f) => {
      const n = document.querySelector(`[data-filtro-n="${f}"]`);
      if (n) n.textContent = f === 'todas' ? estado.linhas.length : conta(FILTROS[f]);
    });
    const prontas = estado.linhas.filter(pronta).length;
    botaoLote.disabled = !prontas || estado.ocupadas.size > 0;
    botaoLote.textContent = prontas ? `Cadastrar as ${prontas} prontas` : 'Cadastrar as prontas';
    nota.textContent = `${estado.linhas.length} carga(s): pendentes de e-mails recebidos e PCs cadastradas de ${diaMesIso(estado.de)} a ${diaMesIso(estado.ate)}, pela coleta.`
      + ' Enter na placa grava e passa para a próxima.'
      + (estado.erpOk ? '' : ' Sem conexão com o ERP agora: as PVs podem estar desatualizadas.')
      + (dados.simulacao ? ' Simulação: nada é gravado no ERP.' : '');
  }

  // A linha é refeita a cada resposta: o foco volta para o mesmo campo da mesma carga.
  function lembrarFoco() {
    const ativo = document.activeElement;
    const tr = ativo && ativo.closest && ativo.closest('tr[data-id]');
    if (!tr || !corpo.contains(tr)) return null;
    return { id: tr.dataset.id, campo: ativo.dataset.campo || (ativo.dataset.acao && `acao:${ativo.dataset.acao}`) || null };
  }
  function devolverFoco(foco) {
    if (!foco || !foco.campo) return;
    const tr = corpo.querySelector(`tr[data-id="${foco.id}"]`);
    if (!tr) return;
    const alvo = foco.campo.startsWith('acao:') ? tr.querySelector(`[data-acao="${foco.campo.slice(5)}"]`) : tr.querySelector(`[data-campo="${foco.campo}"]`);
    if (alvo) alvo.focus({ preventScroll: true });
  }
  function focarProximaPlaca(id) {
    const campos = [...corpo.querySelectorAll('[data-campo="placa"]')];
    const atual = corpo.querySelector(`tr[data-id="${id}"] [data-campo="placa"]`);
    const proximo = campos[campos.indexOf(atual) + 1];
    if (proximo) { proximo.focus(); proximo.scrollIntoView({ block: 'nearest' }); }
  }

  function trocarLinha(nova) {
    nova.busca = textoBusca(nova);
    const i = estado.linhas.findIndex((l) => l.id === nova.id);
    if (i >= 0) estado.linhas[i] = nova; else estado.linhas.push(nova);
    redesenhar(nova.id);
  }
  function redesenhar(id) {
    const l = estado.linhas.find((x) => x.id === Number(id));
    const tr = corpo.querySelector(`tr[data-id="${id}"]`);
    if (!l || !tr) { desenhar(); return; }
    const foco = lembrarFoco();
    const detalhe = corpo.querySelector(`tr[data-detalhe="${id}"]`);
    if (detalhe) detalhe.remove();
    if (!FILTROS[estado.filtro](l)) { tr.remove(); resumir(); return; }  // saiu do filtro: some na hora
    tr.replaceWith(...linhasDe(l));
    resumir();
    devolverFoco(foco);
  }
  const textoBusca = (l) => semAcento([l.cliente, l.ref, l.destino, l.cidade, l.produto, l.pc, l.pv && l.pv.codigo, l.veiculo.placa,
    l.veiculo.placa_carreta, l.veiculo.motorista, l.pv && l.pv.placa, l.pv && l.pv.motorista].join(' '));

  async function carregar() {
    try {
      const r = await api(`/api/veiculos?${dados.consulta}${pedida ? `&carga=${pedida}` : ''}`);
      estado.linhas = r.linhas.map((l) => ({ ...l, busca: textoBusca(l) }));
      estado.erpOk = r.erp_ok; estado.de = r.de; estado.ate = r.ate;
      const primeira = !estado.carregado;
      estado.carregado = true;
      desenhar();
      if (primeira) irParaCargaDoEndereco();
    } catch (erro) {
      if (!estado.carregado) nota.textContent = `Não consegui carregar: ${erro.message}`;
    }
  }

  function irParaCargaDoEndereco() {
    if (!pedida) return;
    let tr = corpo.querySelector(`tr[data-id="${pedida}"]`);
    if (!tr) { escolherFiltro('todas'); tr = corpo.querySelector(`tr[data-id="${pedida}"]`); }
    if (!tr) { avisar('Essa carga não está mais na lista (descartada ou de outro período).', true); return; }
    estado.realce = pedida;  // fica marcada nas atualizações seguintes
    tr.classList.add('realce');
    tr.scrollIntoView({ block: 'center' });
    const placa = tr.querySelector('[data-campo="placa"]');
    if (placa) placa.focus({ preventScroll: true });
  }

  // ---- gravações
  function ocupar(id, sim) {
    if (sim) estado.ocupadas.add(Number(id)); else estado.ocupadas.delete(Number(id));
    const tr = corpo.querySelector(`tr[data-id="${id}"]`);
    if (tr) tr.classList.toggle('ocupada', sim);
    botaoLote.disabled = estado.ocupadas.size > 0 || !estado.linhas.some(pronta);
  }

  const filas = new Map();  // uma requisição por vez por carga
  function enfileirar(id, tarefa) {
    const anterior = filas.get(id) || Promise.resolve();
    const proxima = anterior.catch(() => {}).then(tarefa);
    filas.set(id, proxima);
    proxima.finally(() => { if (filas.get(id) === proxima) filas.delete(id); }).catch(() => {});
    return proxima;
  }

  function salvar(id, corpoPedido) {
    return enfileirar(id, async () => {
      ocupar(id, true);
      const enter = estado.enter && estado.enter.id === Number(id) && estado.enter.campo === 'placa';
      estado.enter = null;
      try {
        const r = await api(`/api/carga/${id}/veiculo`, { json: corpoPedido });
        ocupar(id, false);
        trocarLinha(r.linha);
        if (r.aviso) avisar(r.aviso, true);
        // Enter numa placa que deu certo (com motorista): segue para a placa da próxima carga.
        if (enter && r.linha.veiculo.placa && !r.linha.erros.length && r.linha.veiculo.cod_motorista) focarProximaPlaca(id);
        return true;
      } catch (erro) {
        ocupar(id, false);
        avisar(erro.message, true);
        redesenhar(id);  // volta o campo para o que está guardado
        return false;
      }
    });
  }

  function executar(id, acao, { lote = false } = {}) {
    const l = estado.linhas.find((x) => x.id === Number(id));
    return enfileirar(id, async () => {
      ocupar(id, true);
      try {
        if (acao === 'cadastrar') {
          const r = await api(`/api/carga/${id}/cadastrar`, { json: { aceitar_duplicadas: [] } });
          if (r.simulacao) { mostrarSimulacao(r, `Carga ${l.ref || l.id} · ${l.cliente}`, lote); return true; }
          pcGravada(r.codigo, r.codigo_pv);
          if (!lote) avisar(r.codigo_pv ? `PC ${r.codigo} e PV ${r.codigo_pv} cadastradas${r.whatsapp ? '; WhatsApp na fila' : ''}.` : `PC ${r.codigo} cadastrada (sem PV).`);
          if (!lote) await carregar();  // a carga virou PC (e PV): a lista nova já traz a PV; no lote, recarrega no fim
          return true;
        }
        if (acao === 'gerar_pv') {
          const r = await api(`/api/carga/${id}/gerar-pv`, { json: {} });
          if (r.simulacao) { mostrarSimulacao(r, `PV da PC ${l.pc}`, lote); trocarLinha(r.linha); return true; }
          pcGravada(l.pc, r.codigo_pv);
          if (!lote) avisar(`PV ${r.codigo_pv} gerada para a PC ${l.pc}${r.whatsapp ? '; WhatsApp na fila' : ''}.`);
          trocarLinha(r.linha);
          return true;
        }
        if (acao === 'whatsapp') {
          const destino = l.pv && l.pv.motorista ? ` para ${l.pv.motorista}` : '';
          if (!confirm(`Enviar a programação da PV ${l.pv.codigo}${destino} pelo WhatsApp?\n\nO operacional também recebe.`
            + (l.beta ? '\nBeta: também vai o pedido de vale-pedágio por e-mail para a Beta.' : ''))) return false;
          const r = await api(`/api/carga/${id}/whatsapp`, { json: {} });
          trocarLinha(r.linha);
          if (r.aviso) avisar(r.aviso);
          return true;
        }
        return false;
      } catch (erro) {
        avisar(erro.message, true);
        return false;
      } finally {
        ocupar(id, false);
      }
    });
  }

  // ---- eventos: campos do veículo (compartilhados) e botões da linha
  ligarCamposVeiculo(corpo, ctx);
  corpo.addEventListener('click', (ev) => {
    const tr = ev.target.closest('tr[data-id]');
    const acao = ev.target.closest('[data-acao]');
    if (!tr || !acao) return;
    const id = Number(tr.dataset.id);
    if (!estado.ocupadas.has(id)) executar(id, acao.dataset.acao);
  });

  // ---- filtros, quadros e busca
  const botoesFiltro = [...document.querySelectorAll('[data-filtro]')];
  function escolherFiltro(f) {
    estado.filtro = FILTROS[f] ? f : 'todas';
    botoesFiltro.forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.filtro === estado.filtro)));
    document.querySelectorAll('[data-quadro]').forEach((q) => q.classList.toggle('escolhido', q.dataset.quadro === estado.filtro));
    desenhar();
  }
  botoesFiltro.forEach((b) => b.addEventListener('click', () => escolherFiltro(b.dataset.filtro)));
  document.querySelectorAll('[data-quadro]').forEach((q) => q.addEventListener('click', () => escolherFiltro(estado.filtro === q.dataset.quadro ? 'todas' : q.dataset.quadro)));
  let esperaBusca;
  busca.addEventListener('input', () => { clearTimeout(esperaBusca); esperaBusca = setTimeout(desenhar, 150); });
  busca.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && busca.value) { busca.value = ''; desenhar(); } });

  // ---- cadastro em lote: as prontas (PC + PV, só PC e Gerar PV), uma de cada vez
  botaoLote.addEventListener('click', () => {
    const prontas = estado.linhas.filter(pronta);
    if (!prontas.length) return;
    const n = (f) => prontas.filter(f).length;
    dialogoLote.querySelector('[data-lote-n]').textContent = `${prontas.length} carga${prontas.length === 1 ? '' : 's'}`;
    dialogoLote.querySelector('[data-lote-lista]').replaceChildren(...prontas.map((l) => el('li', {},
      el('b', { class: 'mono', text: l.ref || '—' }), ` · ${l.cliente} → ${l.destino} · coleta ${l.coleta.texto} · `,
      el('b', { text: l.acao === 'gerar_pv' ? `Gerar PV (PC ${l.pc})` : (l.veiculo.placa ? 'PC + PV' : 'Só a PC') }),
      l.veiculo.placa ? ` · ${l.veiculo.placa}${l.veiculo.motorista ? `, ${l.veiculo.motorista}` : ''}` : '',
      l.veiculo.whatsapp ? el('span', { class: 'chip amarelo mini', text: l.beta ? 'WhatsApp + vale-pedágio' : 'WhatsApp' }) : '')));
    const wpp = n((l) => l.veiculo.whatsapp);
    dialogoLote.querySelector('[data-lote-resumo]').textContent = [
      `${n((l) => l.acao === 'cadastrar' && l.veiculo.placa)} PC + PV`, `${n((l) => l.acao === 'cadastrar' && !l.veiculo.placa)} só PC`,
      `${n((l) => l.acao === 'gerar_pv')} Gerar PV`, wpp ? `${wpp} com WhatsApp ao motorista e ao operacional` : 'nenhum WhatsApp'].join(' · ');
    dialogoLote.showModal();
    dialogoLote.querySelector('[data-lote-ok]').focus();
  });
  dialogoLote.querySelector('[data-fechar]').addEventListener('click', () => dialogoLote.close());
  dialogoLote.querySelector('[data-lote-ok]').addEventListener('click', async () => {
    dialogoLote.close();
    const prontas = estado.linhas.filter(pronta);
    let feitas = 0;
    for (const l of prontas) {
      if (!(await executar(l.id, l.acao, { lote: feitas > 0 }))) break;
      feitas += 1;
    }
    if (feitas && !document.getElementById('simulacao').hidden) avisar(`Simulação de ${feitas} carga(s) no painel ao lado.`);
    else if (feitas) avisar(`${feitas} carga(s) gravada(s) no ERP.`);
    await carregar();
  });

  // ---- atualização: a cada 30 s, se ninguém está editando (o status do WhatsApp muda sozinho)
  setInterval(() => {
    const editando = corpo.contains(document.activeElement) && digitando(document.activeElement);
    if (document.visibilityState === 'visible' && !editando && !estado.ocupadas.size && !document.querySelector('dialog[open]')) carregar();
  }, 30000);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible' && !estado.ocupadas.size) carregar(); });
  carregar();
}

// ------------------------------------------------------------------------------------------------
// Encaixe: as cargas sem veículo à esquerda; à direita, o ranking da frota para a carga escolhida
// (/api/carga/<id>/sugestoes). "Usar" grava a placa pela mesma rota da tela Veículos.
// ------------------------------------------------------------------------------------------------
const PARTES_NOTA = { disponibilidade: ['Livre a tempo da coleta', 35], proximidade: ['Perto do local de coleta', 25],
  afinidade: ['Já atende o cliente', 25], capacidade: ['Ocupa bem o veículo', 10], rodizio: ['Rodízio (há quanto tempo saiu)', 5],
  troca: ['Troca de tipo', 0] };
const toneladas = (kg) => `${(kg / 1000).toLocaleString('pt-BR', { maximumFractionDigits: 1 })} t`;
const duracaoMin = (m) => (m < 60 ? `${m} min` : `${Math.floor(m / 60)}h${String(m % 60).padStart(2, '0')}`);
const nomeProprio = (t) => String(t || '').toLowerCase().replace(/(^|\s)\S/g, (x) => x.toUpperCase());

// ---- peças do Encaixe que o mapa (static/mapa.js) também usa
// Os chips de um candidato do ranking: livre quando, distância, quantas vezes atendeu o cliente, ocupação e avisos.
function chipsCandidato(c) {
  const lista = [];
  c.bloqueios.forEach((b) => lista.push(['vermelho', `Bloqueado: ${b}`]));
  lista.push([c.em_viagem ? 'cinza' : 'verde', c.livre]);
  lista.push(['cinza', c.km !== null ? `${c.km} km até a coleta · ${duracaoMin(c.tempo_min)}` : 'Distância desconhecida']);
  const v = c.viagens;
  lista.push(v.remetente ? ['verde', `Fez este remetente ${v.remetente}× em 180 dias`]
    : v.tomador ? ['cinza', `Fez este cliente ${v.tomador}× em 180 dias`] : ['cinza', 'Não atendeu este cliente em 180 dias']);
  if (c.ocupacao !== null) lista.push(['cinza', `Ocupação ${c.ocupacao}%`]);
  c.avisos.forEach((a) => lista.push(['amarelo', a]));
  return el('div', { class: 'cand-chips' }, ...lista.map(([cor, t]) => el('span', { class: `chip mini ${cor}`, text: t })));
}

// "Por que essa nota": cada parte da nota com o máximo dela (recolhido).
function porqueNota(c) {
  return el('details', { class: 'cand-porque' }, el('summary', { text: 'Por que essa nota' }),
    el('ul', {}, ...Object.entries(c.partes).map(([k, v]) => {
      const [rotulo, max] = PARTES_NOTA[k] || [k, 0];
      return el('li', { text: max ? `${rotulo}: ${v} de ${max}` : `${rotulo}: ${v}` });
    })));
}

// Próximo passo da carga (l = linha de tela.linha_veiculo): situação, placa na carga e o botão "Cadastrar PC + PV" /
// "Gerar PV" (data-acao-carga), ou o link para conferir no e-mail. links: que atalhos para outras telas mostrar.
function proximoPassoCarga(l, { ocupado = false, consulta = '', links = ['veiculos', 'mapa'] } = {}) {
  const [classe, rotulo] = situacaoVeiculo(l);
  const caixa = el('div', { class: 'encaixe-estado' }, el('span', { class: `selo-situacao ${classe}`, text: rotulo }));
  if (l.veiculo.placa) caixa.append(el('span', {}, 'Placa na carga: ', el('b', { class: 'mono', text: l.veiculo.placa }),
    l.veiculo.motorista ? ` · ${l.veiculo.motorista}` : ''));
  if (l.acao === 'cadastrar' || l.acao === 'gerar_pv') {
    caixa.append(el('button', { type: 'button', class: 'botao primario peq', 'data-acao-carga': l.acao, disabled: ocupado,
      text: ocupado ? 'Gravando…' : (l.acao === 'gerar_pv' ? 'Gerar PV' : (l.veiculo.placa ? 'Cadastrar PC + PV' : 'Cadastrar só a PC')) }));
  } else if (l.acao === 'conferir') {
    caixa.append(el('a', { class: 'botao peq', href: `/mensagem/${l.mensagem_id}?volta=veiculos#carga-${l.id}`, text: 'Conferir no e-mail' }));
  }
  if (links.includes('veiculos')) caixa.append(el('a', { href: `/veiculos?${consulta}#carga-${l.id}`, text: 'Saída e WhatsApp na tela Veículos' }));
  if (links.includes('mapa')) caixa.append(el('a', { href: urlMapa(consulta, { carga: l.id }), text: 'Ver no mapa' }));
  return caixa;
}

// Cadastrar a PC (com placa, a PV vai junto) ou gerar a PV da PC, pelas rotas de sempre. Na simulação abre a gaveta
// com o que seria gravado. Devolve a resposta (r.simulacao na simulação); o erro sobe para quem chamou mostrar.
async function executarAcaoCarga(l, acao) {
  if (acao === 'cadastrar') {
    const r = await api(`/api/carga/${l.id}/cadastrar`, { json: { aceitar_duplicadas: [] } });
    if (r.simulacao) { mostrarSimulacao(r, `Carga ${l.ref || l.id} · ${l.cliente}`); return r; }
    pcGravada(r.codigo, r.codigo_pv);
    avisar(r.codigo_pv ? `PC ${r.codigo} e PV ${r.codigo_pv} cadastradas${r.whatsapp ? '; WhatsApp na fila' : ''}.` : `PC ${r.codigo} cadastrada (sem PV).`);
    return r;
  }
  if (acao === 'gerar_pv') {
    const r = await api(`/api/carga/${l.id}/gerar-pv`, { json: {} });
    if (r.simulacao) { mostrarSimulacao(r, `PV da PC ${l.pc}`); return r; }
    pcGravada(l.pc, r.codigo_pv);
    avisar(`PV ${r.codigo_pv} gerada para a PC ${l.pc}${r.whatsapp ? '; WhatsApp na fila' : ''}.`);
    return { ...r, codigo: l.pc };
  }
  throw new Error('Ação desconhecida.');
}

function iniciarEncaixe() {
  const dados = JSON.parse(document.getElementById('dados-encaixe').textContent);
  document.getElementById('simulacao').querySelector('[data-fechar-simulacao]').addEventListener('click', fecharSimulacao);
  document.querySelector('[data-periodo-encaixe] select').addEventListener('change', (ev) => ev.target.form.submit());
  const pickups = new Set(dados.pickups);
  const filaEl = document.querySelector('[data-fila-encaixe]');
  const painel = document.querySelector('[data-painel-encaixe]');
  const nota = document.querySelector('[data-nota-encaixe]');
  const soSemPlaca = document.getElementById('so-sem-placa');
  // abertaEm {id, t}: quando a carga foi escolhida na fila (o tempo até o "Usar" vai para o relatório de uso do mapa)
  const estado = { linhas: [], sel: null, r: null, terceiros: false, todos: false, ocupado: false, de: '', ate: '', abertaEm: null };
  const pedida = Number((window.location.hash.match(/^#carga-(\d+)$/) || [])[1]) || null;

  // Pendentes e PCs sem PV, menos as pickups (outra operação); "Só sem placa" mantém a carga escolhida.
  const entra = (l) => veiculoEditavel(l) && !pickups.has(Number(l.cod_frota));
  const lista = () => estado.linhas.filter((l) => entra(l) && (!soSemPlaca.checked || !l.veiculo.placa || l.id === estado.sel));
  const linhaSel = () => estado.linhas.find((l) => l.id === estado.sel);

  async function carregarFila() {
    try {
      const r = await api(`/api/veiculos?${dados.consulta}${pedida ? `&carga=${pedida}` : ''}`);
      estado.linhas = r.linhas; estado.de = r.de; estado.ate = r.ate;
      desenharFila();
    } catch (erro) {
      nota.textContent = `Não consegui carregar as cargas: ${erro.message}`;
    }
  }

  function desenharFila() {
    const ls = lista();
    const itens = [];
    let dia;
    ls.forEach((l, i) => {
      if (i === 0 || l.coleta.data !== dia) {
        dia = l.coleta.data;
        itens.push(el('div', { class: 'encaixe-dia', text: rotuloDia(dia) }));
      }
      const escolhida = l.id === estado.sel;
      itens.push(el('button', { type: 'button', class: `encaixe-carga${escolhida ? ' escolhida' : ''}`, role: 'option',
        'aria-selected': String(escolhida), 'data-id': l.id },
        el('span', { class: 'l1' }, el('b', { text: l.cliente || '—' }), el('span', { class: 'num', text: l.coleta.hora || 'sem hora' })),
        el('span', { class: 'sutil', text: [l.destino, l.cidade].filter(Boolean).join(' · ') }),
        el('span', { class: 'l3' }, l.pedido ? el('span', { class: 'chip cinza mini', text: l.pedido }) : null,
          el('span', { class: 'sutil', text: [l.peso, l.pc ? `PC ${l.pc}` : 'sem PC'].filter(Boolean).join(' · ') }),
          l.veiculo.placa ? el('span', { class: 'chip verde mini mono', text: l.veiculo.placa }) : null)));
    });
    filaEl.replaceChildren(...itens);
    nota.textContent = ls.length ? `${ls.length} carga(s) com coleta de ${diaMesIso(estado.de)} a ${diaMesIso(estado.ate)}. ↑ ↓ trocam de carga; 1 a 9 usam o candidato.`
      : 'Nenhuma carga esperando veículo no período.';
  }

  function escolher(id) {
    if (estado.ocupado) return;
    if (!estado.abertaEm || estado.abertaEm.id !== id) estado.abertaEm = { id, t: performance.now() };
    estado.sel = id; estado.todos = false; estado.r = null;
    desenharFila();
    const botao = filaEl.querySelector(`[data-id="${id}"]`);
    if (botao) botao.scrollIntoView({ block: 'nearest' });
    carregarSugestoes();
  }

  let controle;
  async function carregarSugestoes() {
    const id = estado.sel;
    if (!id) return;
    if (controle) controle.abort();
    controle = new AbortController();
    painel.replaceChildren(el('p', { class: 'sutil', text: 'Montando o ranking da frota…' }));
    try {
      const r = await api(`/api/carga/${id}/sugestoes${estado.terceiros ? '?terceiros=1' : ''}`, { signal: controle.signal });
      if (id !== estado.sel) return;
      estado.r = r;
      desenharPainel();
    } catch (erro) {
      if (erro.name === 'AbortError') return;
      painel.replaceChildren(el('p', { class: 'vazio', text: erro.message }));
    }
  }

  // ---- painel da carga
  function cabecalho(l, r) {
    const c = r.carga;
    const coleta = c.coleta ? quandoIso(c.coleta.replace('T', ' ')) : 'sem data';
    const estadoCarga = proximoPassoCarga(l, { ocupado: estado.ocupado, consulta: dados.consulta });
    const problemas = [...l.erros.map((t) => ['vermelho', t]), ...l.avisos.map((t) => ['amarelo', t])];
    return el('div', { class: 'encaixe-cab' },
      el('strong', { class: 'encaixe-titulo', text: `${l.cliente || '—'} → ${l.destino || '—'}` }),
      el('span', { class: 'sutil', text: [c.pedido || 'tipo de veículo não informado', c.peso ? toneladas(c.peso) : null,
        `coleta ${coleta}`, c.local ? `em ${c.local}` : null, l.pc ? `PC ${l.pc}` : 'ainda sem PC'].filter(Boolean).join(' · ') }),
      c.onu ? el('span', { class: 'chip vermelho mini', text: `Produto perigoso · ONU ${c.onu}` }) : null,
      estadoCarga,
      problemas.length ? el('ul', { class: 'encaixe-avisos' }, ...problemas.map(([cor, t]) => el('li', { class: `chip ${cor}`, text: t }))) : null);
  }

  function cartao(c, i, bloqueado) {
    const melhor = i === 0 && !bloqueado;
    return el('article', { class: `cand${bloqueado ? ' bloqueado' : ''}${melhor ? ' melhor' : ''}` },
      el('div', { class: 'cand-placa' }, el('b', { class: 'mono', text: c.placa }), c.placa_carreta ? el('span', { class: 'sutil mono', text: `+ ${c.placa_carreta}` }) : null),
      el('div', { class: 'cand-quem' }, el('b', { text: c.motorista || 'Sem motorista fixo' }),
        el('span', { class: 'sutil', text: [c.frota, c.lotacao ? `lotação ${toneladas(c.lotacao)}` : null, c.base ? `base ${nomeProprio(c.base)}` : null,
          c.terceiro ? 'terceiro' : null].filter(Boolean).join(' · ') })),
      el('div', { class: 'cand-nota', title: 'Nota de 0 a 100' }, el('b', { text: String(c.nota) }),
        el('span', { class: 'barra-nota' }, el('i', { style: `width:${Math.min(100, c.nota)}%` }))),
      el('button', { type: 'button', class: `botao peq${melhor ? ' primario' : ''}`, 'data-usar': c.placa, disabled: bloqueado || estado.ocupado,
        text: bloqueado ? 'Bloqueado' : (i < 9 ? `Usar (${i + 1})` : 'Usar') }),
      chipsCandidato(c),
      porqueNota(c));
  }

  function desenharPainel() {
    const l = linhaSel();
    const r = estado.r;
    if (!l || !r) return;
    const lida = tempoRelativo(r.frota_em);
    const barra = el('div', { class: 'encaixe-barra' },
      el('label', {}, el('input', { type: 'checkbox', id: 'encaixe-terceiros', checked: estado.terceiros }), ' Incluir terceiros'),
      el('span', { class: 'sutil', text: `Frota lida ${lida || `às ${r.frota_em.slice(11, 16)}`}` }),
      el('button', { type: 'button', class: 'botao peq', 'data-atualizar': true, text: 'Atualizar' }));
    const mostrar = estado.todos ? r.candidatos : r.candidatos.slice(0, 8);
    const partes = [cabecalho(l, r), barra];
    if (r.avisos.length) partes.push(el('ul', { class: 'encaixe-avisos' }, ...r.avisos.map((t) => el('li', { class: 'chip amarelo', text: t }))));
    partes.push(el('h3', { class: 'encaixe-sub', text: `Candidatos (${r.candidatos.length})` }));
    partes.push(mostrar.length ? el('div', { class: 'cands' }, ...mostrar.map((c, i) => cartao(c, i, false)))
      : el('p', { class: 'vazio', text: 'Nenhum veículo serve agora. Veja os bloqueados e os descartados abaixo, ou inclua os terceiros.' }));
    if (r.candidatos.length > mostrar.length) {
      partes.push(el('button', { type: 'button', class: 'botao peq', 'data-todos': true, text: `Mostrar os ${r.candidatos.length}` }));
    }
    if (r.bloqueados.length) {
      partes.push(el('h3', { class: 'encaixe-sub', text: `Bloqueados (${r.bloqueados.length})` }),
        el('p', { class: 'sutil', text: 'Serviriam, mas têm algo vencido ou inativo no cadastro: resolva no ERP para poder usar.' }),
        el('div', { class: 'cands' }, ...r.bloqueados.map((c, i) => cartao(c, i, true))));
    }
    const fora = [...r.descartados.map((d) => el('li', {}, el('b', { class: 'mono', text: d.placa }), ` · ${d.frota || ''} · ${d.motivo}`))];
    if (r.descartados_tipo) fora.push(el('li', { class: 'sutil', text: `${r.descartados_tipo} veículo(s) de outro tipo` }));
    if (r.terceiros_escondidos) fora.push(el('li', { class: 'sutil', text: `${r.terceiros_escondidos} terceiro(s) fora da lista: marque "Incluir terceiros"` }));
    if (fora.length) {
      partes.push(el('details', { class: 'encaixe-descartados' },
        el('summary', { text: `Descartados (${r.descartados.length + r.descartados_tipo})` }), el('ul', {}, ...fora)));
    }
    painel.replaceChildren(...partes);
  }

  // ---- ações
  async function usar(placa) {
    const l = linhaSel();
    const r = estado.r;
    if (!l || !r || estado.ocupado) return;
    const posicao = r.candidatos.findIndex((c) => c.placa === placa);
    const c = r.candidatos[posicao];
    if (!c) return;
    estado.ocupado = true;
    desenharPainel();
    try {
      const aberta = estado.abertaEm && estado.abertaEm.id === l.id ? Math.round((performance.now() - estado.abertaEm.t) / 1000) : null;
      const resp = await api(`/api/carga/${l.id}/veiculo`, { json: { placa, encaixe: {
        posicao: posicao + 1, nota: c.nota, primeiras: r.candidatos.slice(0, 5).map((x) => x.placa), aberta_ha: aberta } } });
      const i = estado.linhas.findIndex((x) => x.id === l.id);
      if (i >= 0) estado.linhas[i] = resp.linha;
      if (resp.aviso) avisar(resp.aviso, true);
      else if (resp.linha.erros.length) avisar(resp.linha.erros.join(' '), true);
      else avisar(`${placa} na carga: ${resp.linha.acao_texto}.`);
    } catch (erro) {
      avisar(erro.message, true);
    } finally {
      estado.ocupado = false;
      desenharFila();
      desenharPainel();
    }
  }

  async function executar(acao) {
    const l = linhaSel();
    if (!l || estado.ocupado) return;
    estado.ocupado = true;
    desenharPainel();
    try {
      const r = await executarAcaoCarga(l, acao);
      if (r.simulacao) return;
      await carregarFila();
      if (!lista().some((x) => x.id === estado.sel)) {
        estado.sel = null; estado.r = null;
        painel.replaceChildren(el('p', { class: 'vazio', text: 'Feito. Escolha a próxima carga à esquerda.' }));
      }
    } catch (erro) {
      avisar(erro.message, true);
    } finally {
      estado.ocupado = false;
      if (estado.r) desenharPainel();
    }
  }

  // ---- eventos
  filaEl.addEventListener('click', (ev) => {
    const b = ev.target.closest('[data-id]');
    if (b) escolher(Number(b.dataset.id));
  });
  painel.addEventListener('click', (ev) => {
    const alvo = ev.target.closest('[data-usar], [data-acao-carga], [data-todos], [data-atualizar]');
    if (!alvo || alvo.disabled) return;
    if (alvo.dataset.usar) usar(alvo.dataset.usar);
    else if (alvo.dataset.acaoCarga) executar(alvo.dataset.acaoCarga);
    else if (alvo.hasAttribute('data-todos')) { estado.todos = true; desenharPainel(); }
    else if (alvo.hasAttribute('data-atualizar')) carregarSugestoes();
  });
  painel.addEventListener('change', (ev) => {
    if (ev.target.id === 'encaixe-terceiros') { estado.terceiros = ev.target.checked; carregarSugestoes(); }
  });
  soSemPlaca.addEventListener('change', desenharFila);
  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape' && !document.querySelector('dialog[open]')) { fecharSimulacao(); return; }
    if (ev.ctrlKey || ev.metaKey || ev.altKey || digitando(document.activeElement) || document.querySelector('dialog[open]')) return;
    if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
      const ls = lista();
      if (!ls.length) return;
      ev.preventDefault();
      const i = ls.findIndex((l) => l.id === estado.sel);
      const j = i < 0 ? 0 : Math.min(ls.length - 1, Math.max(0, i + (ev.key === 'ArrowDown' ? 1 : -1)));
      if (ls[j].id !== estado.sel) escolher(ls[j].id);
    } else if (/^[1-9]$/.test(ev.key) && estado.r && !estado.ocupado) {
      const c = estado.r.candidatos[Number(ev.key) - 1];
      if (c) { ev.preventDefault(); usar(c.placa); }
    }
  });

  // A fila se atualiza a cada minuto (cargas novas, placas postas em outra tela); o ranking, no "Atualizar".
  setInterval(() => { if (document.visibilityState === 'visible' && !estado.ocupado) carregarFila(); }, 60000);
  carregarFila().then(() => { if (pedida && lista().some((l) => l.id === pedida)) escolher(pedida); });
}

// ------------------------------------------------------------------------------------------------
// Painel lateral "PCs/PVs recentes": em todas as telas, abre e fecha pela aba na borda direita.
// ------------------------------------------------------------------------------------------------
function iniciarRecentes() {
  const aba = document.getElementById('aba-recentes');
  const painel = document.getElementById('recentes');
  if (!aba || !painel) return;
  const lista = document.getElementById('recentes-lista');
  const contador = aba.querySelector('[data-recentes-n]');
  // O painel encosta logo abaixo da barra do topo, por cima da barra do e-mail (que fica sob o topo).
  const topo = document.querySelector('.topo');
  const medirTopo = () => { if (topo) document.documentElement.style.setProperty('--alto-barra-topo', `${topo.offsetHeight}px`); };
  medirTopo();
  window.addEventListener('resize', medirTopo);
  const copiarHoje = painel.querySelector('[data-copiar-recentes]');
  const guardado = (chave, valor) => {
    try { if (valor === undefined) return localStorage.getItem(chave); localStorage.setItem(chave, valor); } catch (_) { /* sem storage */ }
    return null;
  };
  let quem = guardado('recentes-quem') === 'todos' ? 'todos' : 'meus';
  let novos = new Set();
  let timer = null;
  const hoje = new Date().toLocaleDateString('sv-SE');

  const dia = (iso) => {
    const d = (iso || '').slice(0, 10);
    if (d === hoje) return 'Hoje';
    const ontem = new Date(Date.now() - 864e5).toLocaleDateString('sv-SE');
    return d === ontem ? 'Ontem' : diaMesIso(d);
  };
  const codigo = (rotulo, valor) => el('button', { type: 'button', class: `pc-mini mono rec-codigo${novos.has(`${rotulo}${valor}`) ? ' novo' : ''}`,
    'data-copiar': valor, 'data-rotulo': rotulo, title: `Copiar o número da ${rotulo}`, 'aria-label': `Copiar ${rotulo} ${valor}` },
  el('span', { class: 'rec-rotulo', text: rotulo }), String(valor));

  function desenhar(itens) {
    lista.replaceChildren();
    if (!itens.length) {
      lista.append(el('p', { class: 'sutil', text: quem === 'meus' ? 'Você não cadastrou PC nos últimos dias. Veja "Todos".' : 'Nenhuma PC cadastrada pelo sistema nos últimos dias.' }));
    }
    let grupo = '';
    itens.forEach((i) => {
      const g = dia(i.quando);
      if (g !== grupo) { grupo = g; lista.append(el('h3', { class: 'rec-dia', text: g })); }
      const pv = i.pv ? codigo('PV', i.pv)
        : el('a', { class: 'rec-sem-pv', href: `/veiculos#carga-${i.id}`, text: 'sem PV: informar placa →' });
      const quemFez = [i.usuario, i.pv_usuario && i.pv_usuario !== i.usuario ? `PV ${i.pv_usuario}` : ''].filter(Boolean).join(' · ');
      lista.append(el('article', { class: `rec-item${novos.has(`PC${i.pc}`) || novos.has(`PV${i.pv}`) ? ' novo' : ''}` },
        el('div', { class: 'rec-codigos' }, codigo('PC', i.pc), pv, i.pv ? linkOrdemColeta(i.pv) : null),
        el('div', { class: 'rec-info' },
          el('b', { text: i.destino || '—' }), el('span', { class: 'sutil', text: [i.cidade, i.peso].filter(Boolean).join(' · ') }),
          el('span', { class: 'sutil', text: [i.cliente, i.ref ? `ref. ${i.ref}` : ''].filter(Boolean).join(' · ') })),
        el('div', { class: 'rec-pe' },
          el('span', { class: 'sutil', text: `${(i.quando || '').slice(11, 16)}${quemFez ? ` · ${quemFez}` : ''}` }),
          el('a', { href: `/mensagem/${i.mensagem_id}#carga-${i.id}`, text: 'abrir' }))));
    });
    const pcsHoje = [...new Set(itens.filter((i) => (i.quando || '').startsWith(hoje)).map((i) => i.pc))];
    copiarHoje.hidden = pcsHoje.length < 2;
    copiarHoje.dataset.copiar = pcsHoje.join(', ');
    contador.hidden = !pcsHoje.length;
    contador.textContent = pcsHoje.length;
  }

  async function carregar() {
    try {
      const r = await api(`/api/recentes${quem === 'todos' ? '?todos=1' : ''}`);
      desenhar(r.itens);
    } catch (erro) { lista.replaceChildren(el('p', { class: 'texto-alerta', text: erro.message })); }
  }

  function abrir(sim) {
    painel.hidden = !sim;
    aba.setAttribute('aria-expanded', String(sim));
    document.body.classList.toggle('com-recentes', sim);
    guardado('recentes-aberto', sim ? '1' : '0');
    clearInterval(timer);
    if (sim) { carregar(); timer = setInterval(() => { if (document.visibilityState === 'visible') carregar(); }, 60000); }
  }

  aba.addEventListener('click', () => abrir(painel.hidden));
  painel.querySelector('[data-fechar-recentes]').addEventListener('click', () => { abrir(false); aba.focus(); });
  painel.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') { ev.stopPropagation(); abrir(false); aba.focus(); } });
  painel.querySelectorAll('[data-recentes-quem]').forEach((b) => {
    b.setAttribute('aria-pressed', String(b.dataset.recentesQuem === quem));
    b.addEventListener('click', () => {
      quem = b.dataset.recentesQuem;
      guardado('recentes-quem', quem);
      painel.querySelectorAll('[data-recentes-quem]').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      carregar();
    });
  });
  // Gravou agora: destaca o código novo e abre o painel (fechar continua valendo até a próxima gravação).
  document.addEventListener('pc-gravada', (ev) => {
    if (ev.detail.pc) novos.add(`PC${ev.detail.pc}`);
    if (ev.detail.pv) novos.add(`PV${ev.detail.pv}`);
    if (painel.hidden) abrir(true); else carregar();
  });
  if (guardado('recentes-aberto') === '1') abrir(true);
  else carregar();  // só para o contador da aba
}
iniciarRecentes();
