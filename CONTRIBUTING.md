# Contributing

Thanks for helping make Water Coupling Atlas better. Feedback from researchers is the most useful kind.

## Report a problem or suggest an idea
Open an [issue](https://github.com/aaronparsons108/water-coupling-atlas/issues/new/choose) and pick a form. For a problem, say what you did, what you expected and what happened, and add the study's settings or a screenshot if you can. Please never paste your USGS API key.

Questions about the methods (how U, the p-value or the watershed correlations are computed) are welcome as ideas. The README's [Methods](README.md#methods) and [Limits to keep in mind](README.md#limits-to-keep-in-mind) sections are a good place to start.

## Change the code
1. Fork the repository and make a branch.
2. Set it up and run the checks (see [Development](README.md#development) in the README):
   ```powershell
   .venv\Scripts\python.exe -m pip install -r requirements-dev.txt
   .venv\Scripts\python.exe -m pytest
   .venv\Scripts\python.exe -m ruff check .
   .venv\Scripts\python.exe -m ruff format .
   ```
3. Keep the research parity tests passing. If a change moves a number, say why in the pull request.
4. Open a pull request that says what changed and how you checked it. The tests run on Ubuntu and Windows with Python 3.12 and 3.13.

Never commit `.env` (it holds your USGS API key) or the `data/` folder.
