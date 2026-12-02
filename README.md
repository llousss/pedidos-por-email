# Pedidos por e-mail

Lê a caixa de e-mail em que os clientes pedem transporte, monta a programação de carga com os códigos do ERP e deixa o operador conferir antes de gravar.

> Cópia anonimizada de um sistema em produção numa transportadora: nomes, dados e endereços foram trocados; a lógica é a original.

## O problema

Os clientes pedem coleta por e-mail, cada um do seu jeito: texto solto, tabela colada no corpo, PDF ou planilha em anexo, às vezes várias ordens de transporte na mesma mensagem. Alguém do Operacional abria cada e-mail, interpretava o pedido e digitava tudo de novo no ERP, traduzindo o nome que o cliente usa para o código que o sistema aceita. É trabalho repetitivo, e um dígito errado manda o caminhão para o lugar errado.

## Como funciona

```mermaid
flowchart LR
    A[Caixa de e-mail<br/>Gmail API, só leitura] --> B[Extração<br/>layout fixo ou Gemini]
    B --> C[De-para<br/>histórico do cliente no ERP]
    C --> D[Conferência<br/>origem de cada campo]
    D --> E[(ERP<br/>PC + PV numa transação)]
    E --> F[Bot de WhatsApp<br/>aviso ao motorista]
```

- **Gatilho:** a captura lê a caixa a cada 3 minutos (`GMAIL_INTERVALO_S`, escopo `gmail.readonly`); o operador também pode enviar `.eml`, PDF ou planilha pela tela. Só é processado e-mail de domínio cadastrado em `remetentes.json` e aprovado em SPF/DKIM.
- **Extração:** clientes com layout fixo têm extrator próprio (`extratores/alfa_ot.py`, `beta_sap.py`, `delta_xlsx.py`); o resto vai ao Gemini, que só pode preencher um schema fixo, com o texto do e-mail marcado como dado.
- **De-para (`depara.py`):** cada campo (tomador, remetente, destinatário, produto, linha, terminais, frota) é resolvido pelo que o operador já confirmou antes, pelo CNPJ, pelo histórico de 18 meses do cliente e, por último, pelo cadastro geral. Cada valor sai como `{valor, rotulo, confianca, origem, candidatos}`; só confiança `alta` dispensa conferência.
- **Conferência (`tela.py`, `templates/mensagem.html`):** cada valor aparece com a origem (E-mail, Histórico com percentual, Regra, IA ou Você) e ligado ao trecho do e-mail de onde saiu. Referência repetida em outra PC recente gera alerta e bloqueia até o operador confirmar.
- **Gravação (`programacao.py`):** o clique em "Cadastrar" grava a programação de carga e os itens numa transação; com placa informada, a programação de veículo (PV) entra na mesma transação. Com o WhatsApp marcado, uma trigger do ERP põe a PV na fila do bot, que é outro sistema.
- **Telas irmãs:** o Encaixe (`sugestao.py`) dá uma nota de 0 a 100 a cada veículo candidato a uma carga; o Mapa da frota (`mapa.py`, `static/mapa.js`) mostra a última posição do rastreador, o status da viagem e a rota por estrada (OSRM).

## Decisões técnicas

- **Procedência em todo campo** — o operador vê por que cada valor foi sugerido e confere rápido, sem confiar no sistema às cegas.
- **Extrator determinístico onde o layout é fixo, IA só no texto livre** — layout conhecido sai previsível e sem custo de IA; na IA, saída presa a um schema e e-mail tratado como dado, para resistir a injeção de instruções.
- **Tudo ou nada no banco** — PC, itens e PV entram numa transação, com numeração `MAX + 1` sob `UPDLOCK, HOLDLOCK`; se um cadastro manual simultâneo pegar o número, a chave primária recusa e o sistema tenta o seguinte.
- **Duplicidade conferida depois da trava** — a busca da mesma referência roda dentro da transação, já com a numeração travada, para duas pessoas não cadastrarem o mesmo pedido ao mesmo tempo.
- **Modo simulação por padrão** — `MODO_SIMULACAO=1` mostra o que seria gravado sem gravar; gravar num banco que não é de teste exige também `GRAVAR_EM_PRODUCAO=1`. Deu para validar com e-mails reais sem risco.
- **De-para que aprende** — cada confirmação do operador fica no SQLite local e passa na frente do histórico na próxima vez que o cliente usar o mesmo nome.

## Stack

- Python, Flask, Waitress
- JavaScript sem framework, Leaflet (local, sem CDN)
- SQL Server (ERP) via `pyodbc`, SQL sempre parametrizado
- SQLite (e-mails, cargas, de-para aprendido, usuários, auditoria)
- Gemini no Vertex AI (`google-genai`), Gmail API
- `pypdf`, `openpyxl`, `xlrd` (leitura de anexos) e `fpdf2` (ordem de coleta em PDF)
- OSRM e OpenStreetMap no mapa
- pytest e GitHub Actions

## Como rodar

Precisa de Python 3.13 e, para falar com o ERP, do ODBC Driver 17 for SQL Server.

```bat
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env
.venv\Scripts\python usuarios.py criar JOANA "Joana Souza"
.venv\Scripts\python app.py
```

A tela abre em `http://localhost:8000` (porta em `PORTA`; o Waitress escuta em `0.0.0.0` para a rede local). `iniciar.bat` faz o último passo.

O sistema depende do banco do ERP, com as tabelas de programação, clientes, produtos, linhas e frota que o SQL espera (`sql/permissoes.sql` lista as tabelas e o que o login precisa). Sem esse banco:

- os testes rodam inteiros, com conexões falsas e SQLite temporário;
- o login e a fila de e-mails abrem, porque vêm do banco local;
- ler um e-mail novo não funciona: o de-para consulta o histórico no ERP, e o texto livre precisa do Gemini (`GOOGLE_PROJECT_ID` e credenciais).

Com `GMAIL_USUARIO` vazio, a captura fica desligada e só vale o envio de arquivo pela tela.

## Testes

```bat
.venv\Scripts\python -m pytest -q
```

Não acessam rede nem banco real. Cobrem os extratores de layout fixo e de planilha, o filtro de assunto e de conversa, o de-para com histórico simulado (tomador, fornecedor, terminais, linha), a montagem das linhas e a gravação com conexão falsa (ordem da trava, colisão de número, duplicidade), a PV e a conferência do veículo, o ranking do Encaixe, o mapa (status, rastro, cache, modo TV por token), a ordem de coleta em PDF, as telas e endpoints Flask, os usuários e as sessões ativas.

## Estrutura

```
app.py              rotas Flask, login, simulação, inicialização
captura_gmail.py    leitura da caixa (Gmail API)
entrada.py          e-mail/anexos -> Mensagem
processamento.py    fila de leitura, filtro de assunto, montagem das propostas
extratores/         layout fixo (alfa_ot, beta_sap, delta_xlsx) e IA (ia_livre)
ia_extracao.py      chamada ao Gemini
depara.py           texto do e-mail -> códigos do ERP, com confiança e origem
programacao.py      proposta, gravação da PC e da PV
veiculo.py          placa, motorista e conferências antes da PV
sugestao.py         Encaixe: ranking de veículos por carga
mapa.py             Mapa da frota
ordem_coleta.py     ordem de coleta em PDF
armazenamento.py    SQLite local
tela.py             o que cada tela mostra
remetentes.json     clientes aceitos, extrator, regras de sugestão (exemplo fictício)
static/, templates/ front-end
sql/                permissões do login no ERP (exemplo)
tests/
```

---

Código publicado para avaliação técnica. Sem licença de uso. Portfólio: https://matheusggl.pages.dev
