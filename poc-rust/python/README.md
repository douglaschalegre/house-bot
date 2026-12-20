# Referência Python

Cópia da implementação anterior, commit `fdbbcaa`, para testes de regressão
e comparação de consumo. O Docker usa somente o Rust na raiz do projeto.
Não inicie esta cópia com as credenciais do bot em produção.

```sh
uv sync --locked
.venv/bin/python -m unittest discover -s tests
```
