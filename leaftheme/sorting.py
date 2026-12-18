"""The sorting game: go through every word once, most common first, and file it by how well it is known.

Each word is shown in Russian; the answer moves it to one of three themes (created on first use).
The queue is every word that has a frequency note (see Word.frequency) and isn't in one of them yet.
"""
ROUND_SIZE = 20
# Rating → theme name
THEMES = {2: 'Paradise', 1: 'Limbo', 0: 'Abyss'}


def _theme(d, rating):
    return d.theme_by_name(THEMES[rating])


def counts(d):
    """{rating: number of words in its theme}"""
    return {rating: len(theme.words) if (theme := _theme(d, rating)) else 0 for rating in THEMES}


def queue(d):
    """Words still to sort, most common first."""
    done = {theme.id for rating in THEMES if (theme := _theme(d, rating))}
    words = [w for w in d.words.values()
             if w.theme not in done and w.translation.strip() and w.frequency is not None]
    return sorted(words, key=lambda w: (-w.frequency, w.id))


def apply(d, results):
    """Move rated words ({word uid: rating}) to their themes. Returns {rating: words moved there}."""
    moved = dict.fromkeys(THEMES, 0)
    for uid, rating in results.items():
        word = d.word_by_uid(uid)
        if word is None or rating not in THEMES:
            continue
        theme = _theme(d, rating) or d.add_theme(THEMES[rating])
        if word.theme != theme.id:
            d.move_word(word.id, theme.id)
        moved[rating] += 1
    return moved
