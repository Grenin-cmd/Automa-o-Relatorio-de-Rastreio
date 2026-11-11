# Automa-o-Relatorio-de-Rastreio

Este repositório contém um protótipo de agente em Python para analisar rastreamento de carretas a partir de um arquivo Excel e gerar um relatório de entradas e saídas em POIs como clientes, postos de gasolina, acostamentos e outros pontos importantes.

## Como usar

1. Instale as dependências:
   ```bash
   python -m pip install -r requirements.txt
   ```
2. Rode a interface web:
   ```bash
   python app.py
   ```
3. Abra o navegador no endereço mostrado no terminal, por exemplo:
   ```text
   http://127.0.0.1:5000/
   ```
4. Use o botão para selecionar seu arquivo CSV ou Excel e clique em "Executar análise".

Ao abrir o sistema, faça login. O usuário inicial é `Victor` com a senha `Victor2005@`.
Depois do login, escolha a funcionalidade na barra lateral. A base de POIs, as regras de IA
e o cadastro de usuários ficam em **Configurações**. O usuário Victor pode autorizar outros
perfis a cadastrar usuários.

O arquivo Excel deve conter colunas com nomes como `timestamp`, `latitude`, `longitude` e `velocidade_kmh` (ou variações compatíveis como `data_hora`, `lat`, `lon`, `speed_kmh`, `Prefixo` e `Identificador`).

Planilhas da nova plataforma que usam `Prefixo`/`Identificador` como identificador do veículo também são aceitas automaticamente, mesmo sem coluna `Placa`.

O painel registra os tempos de leitura/parsing, normalização, cálculos, refinamento, template e compressão no log do servidor e no cabeçalho `Server-Timing`. Arquivos CSV/Excel têm limite de 100 MiB e 500.000 registros; quando ultrapassado, o sistema informa o limite sem descartar linhas silenciosamente. Arquivos já analisados são mantidos em cache em memória por conteúdo enquanto a aplicação estiver ativa.

A lista de POIs é pesquisada e carregada em páginas de 50 itens quando o modal é aberto. A timeline da aba de condução só é calculada quando essa aba é acessada. A série do gráfico destaca eventos, picos e intervalos longos sem registros, e abre por padrão na janela da viagem.

**A IA é opcional e não é chamada automaticamente.** A análise e os relatórios locais funcionam sem IA. Para habilitar os botões explícitos de refinamento, configure `AI_ENABLED=true` e `GEMINI_API_KEY` ou `OPENROUTER_API_KEY`; cada botão pode consumir créditos. O chat só consulta o provedor quando uma pergunta é enviada. Cada solicitação usa uma única chamada ao provedor selecionado (OpenRouter tem precedência se ambas as chaves estiverem configuradas), sem tentativas automáticas em outros modelos/provedores. Por padrão, use `AI_ENABLED=false` para garantir que nenhuma chamada remota seja feita:

```env
AI_ENABLED=false
```

Resultado de refinamento é armazenado em cache em memória por conteúdo, regras e contexto (placa/parâmetros). O botão **Regerar** ignora esse cache somente quando clicado explicitamente.

Observações:
- A auditoria de roteiro não exige mais informar uma placa; quando necessário, ela usa todos os registros compatíveis das planilhas.
- O arquivo carregado fica mantido na sessão do navegador, então você pode trocar a placa e reexecutar a análise sem precisar reenviar o arquivo.
- Linhas sem informação de POI/local são destacadas em uma tabela separada para facilitar a limpeza dos dados.
- Use **Analisar condução** para gerar um relatório local da placa selecionada. O conteúdo é organizado em sub-abas; gráficos, tabelas detalhadas e mapa são montados quando a respectiva aba é aberta. O **Comparativo** cobre todas as placas do arquivo. O painel só apresenta indicadores para campos existentes; ausência de eventos não é prova de condução segura.
- **Exportar relatório completo (PDF)** abre a impressão do navegador para salvar em PDF. Inclui as seções disponíveis, tabelas completas, gráficos, mapa quando houver coordenadas, recomendações locais e recomendações com IA já solicitadas pelo usuário. A exportação não chama IA; a data do cabeçalho é o período dos registros e a data de geração. A interface de impressão permite escolher “Salvar como PDF”.
- Os excessos consecutivos separados por até cinco minutos são agrupados em episódios. POIs com permanência inferior ao padrão de 180 segundos ficam inicialmente recolhidos; ajuste `POI_SHORT_STAY_THRESHOLD_SECONDS` em `analise_conducao.py` se necessário. Os dados completos permanecem no relatório exportado.
- O assistente de condução abre em um painel recolhível e só consulta os dados depois que uma pergunta é enviada. Perguntas fora desse escopo são recusadas. Quando habilitada, a IA recebe apenas métricas agregadas, sem identificadores do veículo ou dados de trajeto.

As exportações CSV da SS Telemática nos formatos **Histórico** (`Data` + `Hora`, velocidade textual como `0 km/h`, normalmente latin-1) e **Histórico completo** (`Data` com horário, velocidade numérica, normalmente cp1252) são lidas com separador `;`. A análise combina data e hora, identifica eventos de início/fim de viagem, ignição e excesso, e exibe POIs e coordenadas quando existem. A média principal considera apenas velocidades acima de zero; tempos de movimento/parada são aproximações entre registros consecutivos de até cinco minutos. Limites só são desenhados quando um valor explícito está no arquivo. O trajeto é um esquema espacial colorido por velocidade, sem mapa-base. Colunas ou eventos ausentes não são inferidos.

Exemplo de arquivo de dependências:
```txt
pandas
openpyxl
```