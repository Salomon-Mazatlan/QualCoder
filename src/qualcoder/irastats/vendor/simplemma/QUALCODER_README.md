# simplemma (copy included in QualCoder)

This folder is a copy of [simplemma](https://github.com/adbar/simplemma) 2.0.0
by Adrien Barbaresi, used by the text statistics module (`qualcoder.irastats.text`) for
lemmatization, so users do not need to install it separately.

Changes made for QualCoder:

- Only the dictionaries of the six languages offered by the module are kept
  (`strategies/dictionaries/data/`: de, en, es, fr, it, pt).
- The two absolute imports in `strategies/dictionaries/trie_dictionary_factory.py`
  are made relative, so the package works under `qualcoder.irastats.vendor`.

## Licences

- The software is distributed under the MIT licence (see `LICENSE`).
- The linguistic data comes from several sources with their own licences. According to
  simplemma's documentation, the lemmatization lists are derived, in order of importance, from:
  the [lemmatization lists](https://github.com/michmech/lemmatization-lists) by Michal Měchura
  (Open Database License), Wiktionary entries packaged by the [Kaikki project](https://kaikki.org/),
  the [FreeLing project](https://github.com/TALP-UPC/FreeLing), the
  [spaCy lookups data](https://github.com/explosion/spacy-lookups-data), the
  [Unimorph project](https://unimorph.github.io/) and the
  [Wikinflection corpus](https://github.com/lenakmeth/Wikinflection-Corpus) by Eleni Metheniti
  (CC BY 4.0 License).
- The licence references shipped with simplemma for these sources are in `licenses/`.

## Citation

Barbaresi A. (2021). Simplemma: a simple multilingual lemmatizer for Python. Zenodo.
https://doi.org/10.5281/zenodo.4673264

## Updating

Replace this folder with the `simplemma` package of a newer release, delete the data files of
the languages not listed above, and redo the two relative imports.
