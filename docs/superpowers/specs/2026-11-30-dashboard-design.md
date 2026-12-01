# Dashboard (tela própria) — design curto

Data: 30/11/2026 · Aprovado: desenho "Tela Início" + aba própria + leitura B + exportar PDF.

## Por quê
Apresentar ao gestor e ao colega que o sistema pode ser adotado pelo setor (com o usuário fazendo a
manutenção): mostrar o que ele entrega hoje, quanto acerta e o que ele enxerga na frota.

## Decisões
- Menu **Operação → Dashboard** (`/dashboard`). Blocos do desenho: **Hoje** (mensagem das carretas e
  dos supervisores do dia, a partir do Histórico), **Confiabilidade** (Histórico: dias, % de linhas
  enviadas sem correção, tempo economizado = 30 min por mensagem gerada, acerto por dia),
  **Destaques da frota** (frase-resumo, maior velocidade com mapa, faixa amarela/vermelha, excessos,
  veículos que mais exigem atenção, GPS sem atualizar) e **Sistema** (último backup, usuários
  ativos, supervisores vinculados, POIs).
- **Outra planilha (B)**: por padrão os destaques usam a planilha da Análise; o dashboard aceita
  enviar outra planilha da SS só para ele (não altera mensagem, edições nem histórico) e voltar
  para a da Análise.
- **Exportar PDF**: botão que abre a impressão do navegador ("Salvar como PDF") com uma folha de
  estilo de impressão (sem menu e botões, cabeçalho com título e data).
