# Automa-o-Relatorio-de-Rastreio

Aplicação web em Python (Flask) para analisar o rastreamento de veículos a partir
de planilhas CSV/Excel e gerar relatórios de entradas e saídas em POIs (clientes,
postos, matriz etc.), paradas não cadastradas, linha do tempo da viagem,
resumo geral por placa (com exportação para Word) e auditoria de roteiro
(planejado × executado por GPS). Não usa IA generativa por API: tudo é calculado no próprio computador.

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

Menu **Operação → Dashboard**:

- **Hoje:** situação das mensagens do dia (carretas e supervisores) e as placas que **exigem atenção** na última
  planilha (nível fuzzy, com o motivo; clique abre o painel da placa).
- **Semana:** mapa de calor do nível de atenção por placa e dia (0 a 100), tendência (último dia × média dos
  anteriores), minutos em excesso e km; e **saídas fora do costume** (saída do último dia a 1 h ou mais da
  mediana das saídas anteriores da placa). A cada planilha da SS enviada, o sistema guarda os números do dia de
  cada placa (também sincronizados pela pasta do setor).
- **Confiabilidade:** dias processados, % de linhas enviadas sem correção, correções aprendidas, tempo
  economizado (30 min por mensagem) e acerto por dia.
- **Destaques da frota** da última planilha (frase-resumo, maior velocidade, faixas, GPS sem atualizar).

**Analisar outra planilha** troca só a planilha do Dashboard. **Exportar PDF** imprime o Dashboard numa página
A4. **Relatório semanal (PDF)** abre uma página para o gestor com a última semana que tem dados: resumo em texto,
km, horas em movimento, excessos (acima de 95 km/h nas carretas e 110 km/h nos carros dos supervisores),
paradas sem POI, mensagens sem correção; tabela por veículo (carretas e supervisores separados); atenção dia a
dia; maiores excessos e paradas não previstas com local (link do mapa); saídas fora do costume.

## Mapa do dia

Aba da Análise de rastreio (substitui a antiga lista "Paradas sem POI"), com o **Relatório histórico completo**
da SS (que tem latitude e longitude): trajeto de cada placa, paradas (tamanho pela duração; **sem POI** em
vermelho), trechos com excesso; filtro por placa e por camada. Ao lado, a lista **Sem POI** (paradas de 10 min ou
mais fora de POI e da lista de locais) e **Todas**; clicar num item leva o mapa até o ponto, com Google Maps,
Street View e o painel da placa. O fundo do mapa vem do OpenStreetMap (precisa de internet); a biblioteca do mapa
(Leaflet) vai junto com o sistema. Planilha sem coordenadas mostra a lista antiga.

## Painel da viagem

Aba da Análise de rastreio (planilhas da SS): por frota e por placa — velocidade máxima com mapa,
faixa amarela/vermelha, excessos (pico e duração), alertas, km rodados, tempo em movimento e aviso
de **GPS sem atualizar**; gráfico de velocidade × hora com marcadores clicáveis e filtros. Por placa, os
números ficam no topo e o resto em sub-abas (Visão geral · Ocorrências · Excessos · POIs · Velocidade ·
Perguntas; a última aberta é lembrada). Por placa, também: pontos de atenção (sem IA), episódios de excesso (registros seguidos viram um episódio, com pico,
duração e local), passagens por POIs da SS (entrada, saída e permanência; passagens com menos de 3 min
ficam de fora), distribuição de velocidade e tempo parado com motor ligado (também na tabela da frota).

**Pergunte sobre a viagem** (no painel da placa): perguntas prontas ou livres (velocidade máxima,
excessos, POIs, tempo parado, km, alertas...), respondidas com os números da planilha.

## Histórico, backup e lista de locais

- **Histórico** (menu Operação): cada planilha da SS enviada salva a mensagem do dia, e cada edição
  por placa também. Em cada dia aparece o que foi gerado pelo sistema × o que foi enviado.
- **Backup automático**: uma cópia do `poi_store.db` por dia em `backups/` (na pasta de dados),
  mantendo as 30 mais recentes. Para restaurar, feche o programa e copie o backup por cima do
  `poi_store.db`.
- **Locais da mensagem** (`locais.csv` na pasta do programa): nome e tipo da Matriz, dos CDs e dos
  destinos frequentes. Em **Base de POIs → Locais da Mensagem do dia**, baixe o arquivo, edite no
  Excel e envie de volta (o sistema confere e aponta a linha com erro). Colunas: Nome na SS (vários
  separados por `|`), Nome na mensagem, Artigo (do/da), Tipo (Matriz, CD, Posto, Restaurante,
  Cliente, Outro), Raio (m), Latitude, Longitude.

## IA local (sem internet)

Nada usa IA generativa por API. A "inteligência" é local e determinística:

- **Nível de atenção** e **confiança das linhas** (`fuzzy.py`, lógica fuzzy Mamdani): veja o painel da viagem e
  a etiqueta **Confira** nas mensagens.
- **Por que esta linha?**: ao abrir uma linha da mensagem, o passo a passo de como ela foi montada (onde passou a
  noite, horário de saída, paradas que entraram ou ficaram de fora e por quê).
- **Aprendendo com as suas correções** (Histórico): compara o que foi gerado com o que foi enviado; uma troca
  repetida em 2 dias ou mais vira sugestão de regra. **Criar regra** adiciona em Regras de texto (categoria
  Mensagem do dia) e a troca passa a ser feita sozinha nas mensagens.
- **Hábitos por placa** e **motivo provável da parada** (painel da placa → Paradas): cada planilha conta as
  paradas de 10 min ou mais por placa e lugar (esquecendo 3 % por dia); o motivo (abastecimento, refeição,
  pernoite, carga/descarga, residência) é estimado por Bayes com o nome do lugar, a duração, a hora e o hábito.
- **erros.log** (pasta de dados; baixe em Cadastros → Sincronização): registro dos erros, para diagnóstico.

## Vários computadores e atualizações

**Pasta de dados:** no executável, o banco (`poi_store.db`), o `locais.csv`, os backups e a configuração
ficam em `%LOCALAPPDATA%\AnaliseFrotas` (o caminho aparece em **Cadastros → Sincronização**), fora da pasta
do programa. Para atualizar, basta trocar o executável: nada se perde. Na primeira vez, o banco que estiver
ao lado do executável é copiado para lá sozinho. Outra pasta pode ser escolhida com `RASTREIO_DATA_DIR`.

**Sincronização dos cadastros** (**Cadastros → Sincronização**): em cada computador, informe a mesma pasta
compartilhada do setor (ex.: `\\servidor\Logistica\AnaliseFrotas`). Cada computador mantém o próprio banco e
os cadastros ficam também no arquivo `AnaliseFrotas_cadastros.json` dessa pasta. Sincroniza ao abrir, depois
de cada cadastro e a cada 5 minutos, comparando registro a registro (este computador × pasta × última
sincronização): alterações e exclusões feitas em computadores diferentes se juntam; se a mesma linha mudou nos
dois, fica a deste computador. Sem a pasta (rede fora), o sistema segue normal e sincroniza depois.

- Compartilhado: Usuários (só o hash da senha, nunca a senha), Base de POIs, Regras de texto, Supervisores e
  vínculos, `locais.csv`, residências aprendidas, hotéis lembrados e hábitos.
- Só em cada computador: Histórico e backups.
- Usuário com o mesmo nome nos dois computadores (ex.: o `admin` criado em cada um) vira um só: fica o que já
  estava na pasta. Ao entrar com um usuário criado em outro computador, o login busca na pasta na hora.

## Usuários, permissões e aparência

Em **Usuários** (só para quem gerencia usuários), cada pessoa recebe as funções que pode usar; todos usam a
Análise, as mensagens, o Histórico e o Dashboard:

- **Editar cadastros:** Base de POIs (importar/excluir), Supervisores, Lista de locais, correções aprendidas.
- **Configurar o sistema:** Sincronização, backup e erros.log.
- **Gerenciar usuários:** criar, excluir, permissões, redefinir senhas e trocar a própria senha.

Quem não tem a função não vê o item no menu e o sistema bloqueia a ação mesmo pelo endereço. A senha nova é
provisória e a pessoa escolhe a sua no primeiro acesso; depois disso, só quem gerencia usuários troca senhas
(para os outros, "Redefinir senha" gera uma nova provisória). Usuários antigos que gerenciavam usuários ficam
com todas as funções; os demais começam sem cadastros/configuração.

**Aparência** (Meu perfil): Claro, Escuro ou Igual ao Windows, por pessoa.

**Backup na pasta do setor:** com a sincronização configurada, o backup diário também é copiado para
`<pasta do setor>\backups\<nome do computador>\` (30 mais recentes).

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
| `RASTREIO_DATA_DIR` | Pasta de dados (padrão no executável: `%LOCALAPPDATA%\AnaliseFrotas`). |
| `PASTA_COMPARTILHADA` | Pasta do setor para sincronizar os cadastros (também dá para definir na tela Sincronização). |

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
(Base de POIs, Supervisores, Sincronização, Usuários). Auditoria de roteiro e Regras de texto saíram do menu (continuam em /auditoria_roteiro e /regras); as correções fixadas como regra aparecem no Histórico. No rodapé, **Meu perfil** (troca de senha) e Sair.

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
| `sincronizacao.py` | Sincronização dos cadastros pela pasta compartilhada (três vias) |
| `fuzzy.py` | Lógica fuzzy Mamdani (nível de atenção e confiança das linhas) |
| `seguranca.py` | CSRF, limite de login, senhas e token de API |
| `utils.py` / `geo.py` | Normalização de texto e números; distâncias |
| `arquivos.py` | Leitura de CSV/Excel e uploads temporários |
| `analise.py` | Paradas não cadastradas, linha do tempo, resumo geral e Word |
| `analisador_rastreio.py` | Motor de detecção de entradas/saídas em POIs |
| `auditoria_roteiro.py` | Auditoria planejado × executado |
| `leitor_universal.py` | Leitura de arquivos de diferentes fornecedores de rastreio |
| `agente_refinamento.py` | Regras de texto (substitua/remova/inclua) e resumo da auditoria, sem IA |
| `mensagem_saidas/perguntas.py` | Perguntas sobre a viagem (respostas a partir dos números) |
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
