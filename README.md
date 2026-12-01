# Automa-o-Relatorio-de-Rastreio

Aplicação web em Python (Flask) para analisar o rastreamento de veículos a partir
de planilhas CSV/Excel e gerar relatórios de entradas e saídas em POIs (clientes,
postos, matriz etc.), paradas não cadastradas, linha do tempo da viagem,
resumo geral por placa (com exportação para Word) e auditoria de roteiro
(planejado × executado por GPS). Opcionalmente, os textos são refinados por IA.

## Instalação

```bash
python -m pip install -r requirements.txt
```

Copie `.env.example` para `.env` e ajuste o que precisar (todas as variáveis são
opcionais).

## Executar

```bash
python app.py
```

O navegador abre automaticamente em `http://127.0.0.1:5000/`.

Por padrão o servidor só aceita conexões **desta máquina**. Para liberar o acesso
a outros computadores da rede, defina `HOST=0.0.0.0` no `.env`.

## Primeiro acesso

Quando o banco não tem nenhum usuário, um administrador é criado automaticamente:

- nome: valor de `ADMIN_INICIAL_USUARIO` (padrão `admin`);
- senha: valor de `ADMIN_INICIAL_SENHA` ou, se vazio, uma senha aleatória exibida
  no console e salva em `senha_inicial_admin.txt` (o arquivo é apagado quando a
  senha é trocada).

No primeiro login a troca de senha é obrigatória. Em **Configurações**, perfis
autorizados podem cadastrar usuários, liberar a permissão de cadastro, desativar
acessos e gerar senhas temporárias.

## Mensagem dos supervisores

1. Em **Cadastros → Supervisores**, cadastre cada supervisor e vincule a placa do carro dele
   (dá para trocar o supervisor de uma placa a qualquer momento).
2. Envie a planilha da SS dos supervisores na **Análise de rastreio** e abra a aba
   **Relatório dos supervisores**.

A mensagem (`*Horário de saída dos Supervisores DD/MM/AAAA*`) traz só as placas vinculadas, na ordem
da planilha, com o nome do vínculo: "Saída da residência as HH:MM.", "Está na residência." ou, em
hotel/pousada, "Saída do Hotel X em Cidade UF as HH:MM.". Placa vinculada sem registros na planilha:
"Está na residência." (com aviso para conferir a última posição na plataforma). Quando a planilha não
mostra a saída, a linha sai "Em trânsito." com aviso — clique na placa e edite.

- **Fora de casa:** o sistema aprende onde fica a residência de cada placa pelos registros parados no POI
  "Residência ..." da SS (salvo no banco a cada planilha). Se o carro passou a noite longe dela (mais de 3 km,
  ou em outra cidade quando a planilha não tem coordenadas), a linha sai "Está em Cidade UF." / "Saída de
  Cidade UF as HH:MM." com aviso para conferir o hotel.
- **Hotel lembrado:** ao editar uma linha como "Está no Mirante do Lago Hotel em Pimenta MG.", o hotel fica
  guardado para aquela placa e cidade e é sugerido nas próximas vezes (com aviso para conferir).
- **Planilha que começa tarde:** se a planilha da placa só começa poucos minutos antes da saída, aparece aviso
  de que a saída pode ter sido antes.
- **Salto de GPS:** um único registro parado em outro lugar, sem movimento antes nem confirmação depois, não
  conta como saída: a linha continua "Está na residência." com aviso. Dois registros seguidos no lugar novo
  contam como saída.
- **Importar de uma mensagem** (em Cadastros → Supervisores): cole uma mensagem já enviada e cada linha
  "PLACA Nome: ..." cadastra o supervisor e vincula a placa.
- Quando a maioria das placas da planilha é de supervisores, ela abre direto na aba **Relatório dos supervisores**. Edições, Word e Histórico (aba
Supervisores) funcionam como na mensagem das carretas.

## Dashboard

Menu **Operação → Dashboard**: o que o sistema entregou hoje (mensagens das carretas e dos
supervisores), a confiabilidade a partir do Histórico (dias processados, % de linhas enviadas sem
correção, tempo economizado — 30 min por mensagem —, acerto por dia), os destaques da frota da
última planilha (frase-resumo, maior velocidade com mapa, faixas, veículos que mais exigem atenção,
GPS sem atualizar) e dados do sistema (backup, usuários, supervisores, POIs).
**Analisar outra planilha** troca só a planilha do dashboard (a mensagem do dia não muda).
**Exportar PDF** abre a impressão do navegador ("Salvar como PDF"), numa página A4.

## Painel da viagem

Aba da Análise de rastreio (planilhas da SS): por frota e por placa — velocidade máxima com mapa,
faixa amarela/vermelha, excessos (pico e duração), alertas, km rodados, tempo em movimento e aviso
de **GPS sem atualizar**; gráfico de velocidade × hora com marcadores clicáveis e filtros. Por placa, os
números ficam no topo e o resto em sub-abas (Visão geral · Ocorrências · Excessos · POIs · Velocidade ·
Perguntas; a última aberta é lembrada). Por placa, também: pontos de atenção (sem IA), episódios de excesso (registros seguidos viram um episódio, com pico,
duração e local), passagens por POIs da SS (entrada, saída e permanência; passagens com menos de 3 min
ficam de fora), distribuição de velocidade e tempo parado com motor ligado (também na tabela da frota).

**Pergunte sobre a viagem** (no painel da placa): perguntas prontas ou livres (velocidade máxima,
excessos, POIs, tempo parado, km, alertas...). Com a IA desligada (padrão), a resposta sai dos números da
planilha. Com `AI_ENABLED=true` e uma chave de IA, as respostas usam a IA (só com os números agregados,
sem trajeto) e aparece o botão **Sugestões da IA**; se a IA falhar, volta a resposta calculada.

## Histórico, backup e lista de locais

- **Histórico** (menu Operação): cada planilha da SS enviada salva a mensagem do dia, e cada edição
  por placa também. Em cada dia aparece o que foi gerado pelo sistema × o que foi enviado.
- **Backup automático**: uma cópia do `poi_store.db` por dia em `backups/` (na pasta do programa),
  mantendo as 30 mais recentes. Para restaurar, feche o programa e copie o backup por cima do
  `poi_store.db`.
- **Locais da mensagem** (`locais.csv` na pasta do programa): nome e tipo da Matriz, dos CDs e dos
  destinos frequentes. Em **Base de POIs → Locais da Mensagem do dia**, baixe o arquivo, edite no
  Excel e envie de volta (o sistema confere e aponta a linha com erro). Colunas: Nome na SS (vários
  separados por `|`), Nome na mensagem, Artigo (do/da), Tipo (Matriz, CD, Posto, Restaurante,
  Cliente, Outro), Raio (m), Latitude, Longitude.

## Esqueci a senha

No computador onde o sistema roda:

1. Feche o programa.
2. Na pasta do programa (onde fica o `poi_store.db`), crie um arquivo `redefinir_senha.txt`
   contendo só o nome do usuário (ex.: `Victor`).
3. Abra o programa. A senha temporária aparece na janela do console e fica salva em
   `senha_inicial_admin.txt`. O arquivo do pedido é apagado sozinho.
4. Entre com a senha temporária e defina a nova.

Se o nome não existir, nada muda e o motivo fica em `redefinir_senha_resultado.txt`.
Um administrador também pode usar **Usuários → Redefinir senha** para outra pessoa.

## Variáveis de ambiente

| Variável | Para que serve |
|---|---|
| `FLASK_SECRET_KEY` | Assina o cookie de sessão. Se vazia, é gerada e salva em `.secret_key`. |
| `ADMIN_INICIAL_USUARIO` / `ADMIN_INICIAL_SENHA` | Primeiro administrador (veja acima). |
| `HOST` / `PORT` | Endereço e porta do servidor (padrão `127.0.0.1:5000`). |
| `API_TOKEN` | Token das rotas `/api/*` (`Authorization: Bearer <token>` ou `X-API-Key`). Sem ele, as APIs exigem usuário logado. |
| `RASTREIO_DATA_DIR` | Pasta do banco `poi_store.db` e da chave secreta (padrão: pasta do programa). |
| `OPENROUTER_API_KEY` / `GEMINI_API_KEY` | Chaves dos provedores de IA (opcionais). Sem elas o sistema tenta o Ollama local e, por fim, aplica as regras sem IA. |
| `AI_ENABLED` | Liga a IA (`true`). Desligada por padrão: as regras são aplicadas sem IA. |
| `GEMINI_TIMEOUT_MS` | Tempo máximo de cada chamada de IA (padrão 8000). |

## Formato das planilhas

A planilha de rastreamento deve ter colunas de data/hora, velocidade e posição,
com nomes como `timestamp`/`data_hora`/`data`, `velocidade_kmh`/`velocidade`,
`latitude`/`lat` e `longitude`/`lon` (ou um link do Google Maps), além de `placa`.

- O arquivo carregado fica associado à sessão, então dá para trocar a placa e
  reexecutar a análise sem reenviar o arquivo.
- A auditoria de roteiro não exige informar uma placa; quando necessário, ela usa
  todos os registros compatíveis.

## Telas

Barra lateral com **Operação** (Análise de rastreio, Auditoria de roteiro) e **Cadastros**
(Base de POIs, Regras de IA, Usuários). No rodapé, **Meu perfil** (troca de senha) e Sair.

## Mensagem do dia (WhatsApp)

Na **Análise de rastreio**, envie a planilha da SS (**Relatório histórico completo**, exportado a
partir das **21:00 do dia anterior**). A aba **Mensagem do dia** abre com uma linha por placa:

- clique na placa para **editar a linha** (Salvar / Voltar ao original);
- a **Mensagem completa** (com as edições) fica no fim da página para selecionar e colar no grupo,
  e também sai no **Word**;
- **Excel p/ cadastro na SS**: pontos sem POI com nome sugerido (OpenStreetMap), latitude,
  longitude e link do Google Maps, para o aprendiz cadastrar na SS.

Regras: o local onde a carreta passou a noite sempre aparece; Matriz e CDs com chegadas e saídas;
postos e restaurantes só com 30 min ou mais; manobras de pátio contam como uma parada; horário de
saída = quando o veículo volta a andar (> 3 km/h); antes da meia-noite, "de ontem".
Nomes: Matriz, CDs e destinos frequentes vêm de uma lista fixa (`mensagem_saidas/unidades.py`);
os demais usam o nome do POI da SS. As outras abas (Relatório por placa, Linha do tempo,
Paradas sem POI) também aceitam outras planilhas de rastreamento.

## Estrutura do código

| Arquivo | Responsabilidade |
|---|---|
| `app.py` | Cria o app Flask, registra as rotas, CSRF e inicia o servidor |
| `config.py` | Carrega o `.env` e define os diretórios |
| `banco.py` | SQLite: tabelas, migrações, usuário inicial, POIs e regras |
| `seguranca.py` | CSRF, limite de login, senhas e token de API |
| `utils.py` / `geo.py` | Normalização de texto e números; distâncias |
| `arquivos.py` | Leitura de CSV/Excel e uploads temporários |
| `analise.py` | Paradas não cadastradas, linha do tempo, resumo geral e Word |
| `analisador_rastreio.py` | Motor de detecção de entradas/saídas em POIs |
| `auditoria_roteiro.py` | Auditoria planejado × executado |
| `leitor_universal.py` | Leitura de arquivos de diferentes fornecedores de rastreio |
| `agente_refinamento.py` | Refinamento de textos por IA (com regras aplicadas sem IA como reserva) |
| `mensagem_saidas/perguntas.py` | Perguntas sobre a viagem (respostas locais e IA opcional) |
| `analise_conducao.py` | Análise de condução: episódios de excesso, visitas a POIs e comparativo entre placas |
| `mensagem_saidas/` | Mensagem do dia: leitura da SS, paradas, lista fixa de locais, regras, sugestão de nomes e Excel |
| `rotas/` | Blueprints: `auth`, `analise`, `configuracoes`, `auditoria`, `api`, `mensagem` |

## Testes

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Os testes usam um banco temporário e não alteram o `poi_store.db`. O GitHub
Actions roda a suíte a cada push (`.github/workflows/testes.yml`); o executável
Windows é gerado manualmente pelo workflow `Compilar Executavel Windows`.
