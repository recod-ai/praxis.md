# Tutorial: seguindo o protocolo de pesquisa no praxis.md

Este guia mostra como seguir os dois protocolos do laboratório — o
**Protocolo de Investigação** (P&D orientada a hipóteses) e o **Protocolo de
Artefato** (consolidação de descobertas) — dentro do praxis.md. Ele não repete
*por que* o protocolo funciona assim; leia esses dois documentos antes. Aqui
fica a parte de *onde clicar*.

Os nomes de botões, campos e status aparecem em inglês, exatamente como estão
na interface.

## Resumo

| Conceito do protocolo | No praxis.md |
|---|---|
| Card de Investigação | Um item no quadro **Investigations** |
| Card de Tarefa | Um item no quadro **Tasks** — precisa pertencer a uma investigação |
| Relatório de Desfecho | A última seção do corpo da investigação |
| Evidência Técnica | Uma **nota** com seus gráficos/logs, citada na investigação |
| Artefato | Um item no quadro **Artifacts**, com investigações em **Evidence** |

A única regra que o app impõe: **nenhuma tarefa órfã.** Não dá para criar uma
tarefa sem escolher a investigação a que ela serve.

## 1. Encontre seu projeto

Na barra lateral, clique no nome do projeto para expandi-lo. Um projeto de
pesquisa mostra quatro entradas:

- **Investigations** — as perguntas de pesquisa
- **Tasks** — o trabalho de engenharia por trás delas
- **Artifacts** — artigos, patentes e releases de software
- **Notes** — notas livres, registros de experimentos, gráficos, PDFs

Cada quadro tem uma visão **List** e uma **Kanban** (no canto superior
direito), e suas próprias colunas:

```
Investigations: proposal → in_progress → outcome → done
Tasks:          backlog → in_progress → done
Artifacts:      drafting → polishing → internal_review → submitted
```

> Projetos que já existiam antes da adoção do protocolo foram convertidos
> automaticamente: toda tarefa antiga virou uma investigação e manteve seu
> status, então o quadro Investigations desses projetos pode mostrar as
> colunas antigas (backlog, ready, review…). Um admin do projeto pode
> trocá-las em **Settings → Statuses → Board: Investigations**.

## 2. Abra uma investigação

1. Vá em **Investigations** e clique em **+** (ou em **+ Add investigation**
   abaixo de uma coluna).
2. Preencha:
   - **Title** — a pergunta, em uma frase.
   - **Hypothesis** — o que você quer descobrir ou provar.
   - **Proof criterion** — a métrica, benchmark ou log que vai responder à
     pergunta.
3. Mantenha o template **investigation.md** selecionado e clique em
   **Create**.

A investigação abre. À esquerda, o painel de cabeçalho guarda a hipótese e o
critério de prova (editáveis depois, pelo owner, no modo de leitura). À
direita, o corpo vem do template:

- **Context** e **Methodology** — opcionais; preencha só em perguntas de
  nível "paper".
- **Outcome report** — deixe em branco por enquanto; você preenche ao fechar
  (passo 5).

Mova para **in_progress** quando o trabalho começar — arraste o card no
Kanban, ou mude o **Status** no painel de cabeçalho.

## 3. Quebre em tarefas

Com a investigação aberta, clique em **+ Add task** na seção **Tasks** do
painel de cabeçalho — a investigação já vem selecionada. (Também dá para
criar tarefas pelo quadro **Tasks**; nesse caso, escolha a investigação no
campo **Investigation**, que é obrigatório.)

Tarefas são engenharia pura — sem hipótese. Escreva *o que* construir ou
rodar ("Implementar a máscara de Bernoulli no jaxmoo", "Ajustar
hiperparâmetros no cluster"). O template **engineering.md** traz uma seção
*What* e um checklist de *Acceptance criteria*: só validação funcional ("roda
de ponta a ponta sem estourar memória").

No quadro Tasks, cada card mostra a investigação a que pertence. Um card com o
selo vermelho **no investigation** é uma tarefa antiga sem pai — abra-a e
defina a **Investigation** no painel de cabeçalho.

## 4. Faça o trabalho

Nada de novo aqui — as ferramentas de sempre do praxis.md valem para os três
quadros:

- **Assigned to** — quem trabalha no item. Só o **owner** edita o cabeçalho
  (status, campos, vínculos); as pessoas atribuídas editam o corpo.
- **Ask owner to change…** — se você está atribuído mas não é o owner, peça a
  mudança de status em vez de fazê-la.
- **⚡ (Now)** — fixe na sua Home o que você está fazendo hoje.
- **Version history** — todo salvamento fica guardado; qualquer versão pode
  ser restaurada.

**Registrando evidências pelo caminho:** gráficos, tabelas e logs vão em
**Notes**, que aceitam uploads (imagens, PDFs) e os exibem no texto. Um bom
padrão:

1. Em **Notes**, crie uma nota com o template **experiment.md** (uma por
   execução ou por lote de execuções) e faça upload dos gráficos na pasta
   dela.
2. No painel de cabeçalho da nota, defina **Related task** como a
   investigação — a nota passa a aparecer em **Related notes** na
   investigação.

## 5. Feche a investigação

Quando todas as tarefas de uma investigação sua estão concluídas, ela aparece
em **Home → To close**. (Essa aba só aparece quando há algo nela.)

1. Abra a investigação e clique no lápis para editar.
2. Preencha as seções do **Outcome report**:
   - **Direct answer** — a conclusão objetiva.
   - **Surprises** — qualquer coisa inesperada ou contraintuitiva no caminho.
     Não pule esta; é a memória do laboratório.
   - **Technical evidence** — cite suas notas de evidência: clique em
     **Attach note** (📎) e escolha a nota. Ela é inserida como
     `[[knowledge-…]]` e aparece como link.
   - **IP / publication potential** — o método é novo e não óbvio em relação
     à literatura? Responda *sim* ou *não*, com uma frase explicando.
3. Mova para **done**. Enquanto os resultados já saíram mas o relatório ainda
   não foi escrito, deixe em **outcome**.

## 6. Transforme descobertas em um artefato

Quando uma ou mais investigações fechadas dizem **sim** em IP / publication
potential, alguém abre um artefato. Nada é criado automaticamente — olhe os
**Artifacts** existentes antes: uma descoberta nova pode caber em um que já
está aberto.

1. Vá em **Artifacts** e clique em **+**.
2. Escolha o **Artifact type**: *Paper*, *Patent / IP* ou *Software
   release*. O template correspondente é selecionado para você (**paper.md**,
   **patent.md** ou **release.md**).
3. Dê como título o nome provisório da submissão, patente ou release.
4. No painel de cabeçalho, adicione as investigações que o sustentam em
   **Evidence**. Cada uma aponta de volta: a investigação passa a listá-lo
   em **Cited by artifacts**.
5. Preencha primeiro **Central problem** (um parágrafo) e **Core claims** (2
   a 3 pontos) — são a espinha dorsal; o resto do template parte deles.

Depois, avance pelo quadro, como no Protocolo de Artefato:

- **drafting** — texto base, diagramas, matemática.
- **polishing** — revisão de literatura, figuras padronizadas a partir das
  evidências das investigações, template da conferência.
- **internal_review** — o grupo lê criticamente e ataca as claims. Atribua os
  revisores para que o item apareça para eles.
- **submitted** — enviado, ou tag de release publicada.

Um artefato é para escrever e empacotar, não para experimentar. Se a revisão
encontrar uma lacuna que exige um novo experimento, abra uma nova
investigação para ela e adicione-a em **Evidence** quando estiver fechada.

## Situações comuns

**"Preciso de uma tarefa que não cabe em nenhuma investigação."** Então,
pelo protocolo, ela ainda não é necessária — ou existe uma pergunta que
ninguém escreveu. Escreva a investigação primeiro.

**"Uma investigação antiga na verdade é só uma tarefa."** Abra-a e, no painel
de cabeçalho, defina primeiro a **Parent investigation**, depois mude o
**Kind** para *Task*. (A ordem inversa é recusada: uma tarefa não pode
existir sem sua investigação, nem por um segundo.)

**"Quero mudar uma investigação para outro tipo, mas ela tem tarefas."** Mova
as tarefas para outra investigação antes — o app não as deixa órfãs.

**"Não consigo editar a hipótese."** Só o owner do item edita o painel de
cabeçalho. Peça a mudança ao owner, ou peça que transfira a posse (o ⇄ ao
lado do nome do owner).

**"O projeto não mostra Investigations/Tasks/Artifacts."** Alguém desligou o
workflow; o admin do projeto religa em **Settings → Research workflow**.
Projetos novos já começam com ele ligado.
