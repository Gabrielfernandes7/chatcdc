# Changelog

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/). O projeto ainda não tem versões publicadas.

## [Não lançado]

### Adicionado
- Índice por parágrafo e inciso: além do artigo inteiro, cada trecho vira um vetor que aponta para o artigo.
- Glossário `concepts.json`, que liga termos do dia a dia a artigos do CDC.
- 12 perguntas em linguagem coloquial na avaliação e Recall@K por grupo de perguntas.

### Alterado
- O modelo recebe, além do artigo, o trecho que mais se aproxima da pergunta.
- Contexto do modelo (`num_ctx`) de 4096 para 8192 tokens.
- O título usado no embedding passou a ser só o nível mais próximo da hierarquia.
- A próxima ingestão de cada fonte reindexa automaticamente.

### Corrigido
- Art. 39 e Art. 43 não eram recuperados para as perguntas q07 e q14.

### Problemas conhecidos
- O modelo de 4B ainda pode citar o inciso errado ou atribuir texto a uma norma que não existe. A conferência de citações só valida o número do artigo e do decreto, não o inciso.
- Algumas perguntas coloquiais são recusadas mesmo com o artigo certo recuperado.

## 2026-12-04 — Decreto 7.962/2013 (`80fea71`)

### Adicionado
- Segunda fonte: Decreto 7.962/2013 (comércio eletrônico), com `POST /admin/ingest/dec7962`.
- Identificadores com a norma (`Art. 5 (Decreto 7.962/2013)`) e conferência de citações que distingue a norma.

## 2026-12-04 — Interface, conversas e cache (`79f0db0`)

### Adicionado
- Interface com daisyUI/Tailwind sem servidor Node, componentes Pug, barra lateral ocultável, tema escuro e ícones SVG próprios.
- Criar, renomear, excluir e buscar conversas.
- Resposta em streaming com botão de parar; cache de respostas no SQLite.
- Catálogo canônico de dispositivos que valida as referências recuperadas.

### Segurança
- Cabeçalhos de segurança (CSP) na página e Markdown renderizado sem HTML.

## 2026-12-04 — Prova de conceito (`b2cb9e8`)

### Adicionado
- Ingestão do CDC, recuperação com ChromaDB, respostas com `gemma3:4b` via Ollama, histórico em SQLite, API FastAPI e testes.
