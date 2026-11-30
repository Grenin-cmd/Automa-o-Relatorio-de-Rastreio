# Painel da viagem + Supervisores — design (curto)

Data: 30/11/2026 · Situação: usuário pediu para começar (formato do relatório dos supervisores
aguarda planilha + mensagem de exemplo).

## Por quê
- O usuário tinha, na versão do Codespaces que não foi commitada, um dashboard de análise da viagem
  (pico de velocidade, faixa amarela/vermelha com horário e link do mapa). Quer de volta, moderno,
  fácil de entender e **interativo**.
- Há dois relatórios: o das carretas (Mensagem do dia, já feito) e o dos **supervisores**. Os
  supervisores trocam de carro; é preciso associar e trocar supervisor ↔ veículo numa tela, e o
  relatório deve sair "UJH-7898 Leandro: Está na residência." em vez de "…Residência do Leandro".

## Decisões (minhas, corrigíveis)
1. **Painel da viagem** = nova aba da Análise de rastreio (`?aba=painel`), para planilhas da SS
   (usa os eventos da SS). Período: o arquivo inteiro.
   - **Frota**: tabela por placa (velocidade máxima, faixa amarela, faixa vermelha, excessos,
     km rodados, tempo em movimento) — clicar abre a placa.
   - **Placa**: números (velocidade máxima com hora/local/mapa; contagens de faixa amarela,
     faixa vermelha e excessos; km; tempo em movimento/parado; paradas), **gráfico de velocidade
     × hora** com marcadores dos eventos (passar o mouse mostra hora/velocidade/local; clicar abre
     o Google Maps; botões liga/desliga por tipo de evento) e tabela de ocorrências com filtro.
   - Gráfico em SVG + JavaScript próprio (sem biblioteca externa: funciona sem internet).
   - Eventos: `FAIXA AMARELA`, `FAIXA VERMELHA`, excesso = `EXCESSO VELOCIDADE…` até
     `RETORNOU VELOCIDADE…` (pico e duração), alertas (`FURTO DE COMBUSTIVEL`, `BATENDO
     TRANSMISSÃO`, `EXCEDE…`). Mapa: coordenadas quando houver; senão busca pelo endereço.
   - km rodados: soma das distâncias entre registros consecutivos (só com coordenadas).
2. **Supervisores** = tela própria em Cadastros (`/supervisores`): cadastrar supervisor (renomear,
   excluir), vincular placa (com sugestões das placas da planilha atual), **trocar o supervisor de
   uma placa** num seletor, desvincular. Banco: `supervisores(id, nome)` e
   `vinculos_supervisor(placa PK, supervisor_id, atualizado_em)` — uma placa tem um supervisor.
3. **Relatório dos supervisores**: o antigo Resumo geral volta para **todas** as planilhas (inclusive
   SS) como aba "Relatório dos supervisores". O nome de cada placa vem do vínculo (se houver) e, na
   residência, a frase fica "Está na residência." / "Saída da residência as HH:MM.". O formato fino
   será ajustado com o exemplo real do usuário (gabarito, como nas carretas).

## Fora do escopo agora
Regras finas do relatório dos supervisores (aguardam exemplo); integração do Codespaces.
