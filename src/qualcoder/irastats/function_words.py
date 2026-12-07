# -*- coding: utf-8 -*-

"""
This file is part of QualCoder.

QualCoder is free software: you can redistribute it and/or modify it under the
terms of the GNU Lesser General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later version.

QualCoder is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY;
without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
See the GNU General Public License for more details.

You should have received a copy of the GNU Lesser General Public License along with QualCoder.
If not, see <https://www.gnu.org/licenses/>.

Authors: Colin Curtain C, Kai Droege, Justin Missaghieh--Poncet, Lorenzo Salomao
https://github.com/ccbogel/QualCoder
https://qualcoder.wordpress.com/
https://qualcoder.org/
"""

"""Function words for lexicometry: closed word classes only.

IRaMuTeQ makes articles, determiners, pronouns, prepositions, conjunctions and
auxiliary verbs supplementary forms, and keeps nouns, verbs, adjectives and
adverbs active. These lists follow that rule. They are written for this module
and deliberately leave out content words (work, time, country...), which the
general stopword lists of qualcoder.stopwords also remove.
Auxiliary verbs are listed with their infinitive and common inflections; with
lemmatization on, the infinitive alone already covers every inflection.
"""

import logging
from pathlib import Path
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

_ES = """
el la los las lo un una unos unas al del
este esta estos estas esto ese esa esos esas eso aquel aquella aquellos aquellas aquello
mi mis tu tus su sus nuestro nuestra nuestros nuestras vuestro vuestra vuestros vuestras
mío mía míos mías tuyo tuya tuyos tuyas suyo suya suyos suyas
yo tú él ella ello nosotros nosotras vosotros vosotras ellos ellas usted ustedes
me te se nos os le les mí ti conmigo contigo consigo algo alguien nadie
que qué quien quién quienes quiénes cual cuál cuales cuáles cuyo cuya cuyos cuyas
donde dónde adonde cuando cuándo como cómo cuanto cuánto cuanta cuánta cuantos cuántos cuantas cuántas
algún alguno alguna algunos algunas ningún ninguno ninguna ningunos ningunas
otro otra otros otras mismo misma mismos mismas tanto tanta tantos tantas
todo toda todos todas cada varios varias demás cualquier cualquiera cualesquiera ambos ambas sendos sendas
a ante bajo con contra de desde durante en entre hacia hasta mediante para por según sin sobre tras
y e ni o u pero sino aunque porque pues si mientras conque
haber he has ha hemos habéis han hay había habías habíamos habíais habían hube hubiste hubo hubimos
hubisteis hubieron habré habrás habrá habremos habréis habrán habría habrías habríamos habríais habrían
haya hayas hayamos hayáis hayan hubiera hubieras hubiéramos hubierais hubieran hubiese hubieses
hubiésemos hubieseis hubiesen habiendo habido
ser soy eres es somos sois son era eras éramos erais eran fui fuiste fue fuimos fuisteis fueron
seré serás será seremos seréis serán sería serías seríamos seríais serían sea seas seamos seáis sean
fueras fuéramos fuerais fueran fuese fueses fuésemos fueseis fuesen siendo sido
estar estoy estás está estamos estáis están estaba estabas estábamos estabais estaban estuve estuviste
estuvo estuvimos estuvisteis estuvieron estaré estarás estará estaremos estaréis estarán estaría
estarías estaríamos estaríais estarían esté estés estemos estéis estén estuviera estuvieras
estuviéramos estuvierais estuvieran estuviese estuviesen estando
"""

_FR = """
le la les l un une des du de d au aux
ce cet cette ces ça cela ceci celui celle ceux celles celui-ci celle-ci ceux-ci celles-ci
mon ma mes ton ta tes son sa ses notre nos votre vos leur leurs
je j tu il elle on nous vous ils elles me m te t se s lui y en moi toi soi eux
qui que qu quoi dont où lequel laquelle lesquels lesquelles auquel auxquels auxquelles duquel desquels
desquelles quel quelle quels quelles
à après avant avec chez contre dans depuis derrière dès devant durant entre envers hors jusque jusqu
malgré par parmi pendant pour sans selon sous sur vers
et ou ni mais or donc car quand si comme lorsque lorsqu puisque puisqu quoique quoiqu
tout toute tous toutes chaque aucun aucune nul nulle autre autres même mêmes plusieurs
certain certaine certains certaines quelque quelques
être suis es est sommes êtes sont étais était étions étiez étaient fus fut fûmes fûtes furent
serai seras sera serons serez seront serais serait serions seriez seraient sois soit soyons soyez soient
fusse fût été étant
avoir ai as a avons avez ont avais avait avions aviez avaient eus eut eûmes eûtes eurent aurai auras
aura aurons aurez auront aurais aurait aurions auriez auraient aie aies ait ayons ayez aient eusse eût
eu ayant
"""

_EN = """
the a an this that these those my your his her its our their mine yours hers ours theirs
i me you he him she it we us they them myself yourself himself herself itself ourselves yourselves themselves
who whom whose which what where when why how
of in on at by for with about against between into through during before after above below to from
up down over under than among within without upon onto
and or nor but so yet if because as while although though since unless until whether
all any both each every some such other another same either neither
be am is are was were been being have has had having do does did doing
will would shall should can could may might must
i'm i've i'd i'll you're you've you'd you'll he's she's it's we're we've we'd we'll they're they've
they'd they'll that's there's isn't aren't wasn't weren't hasn't haven't hadn't doesn't don't didn't
won't wouldn't shan't shouldn't can't cannot couldn't mustn't
"""

_PT = """
o a os as um uma uns umas ao à aos às do da dos das no na nos nas num numa dum duma pelo pela pelos pelas
este esta estes estas isto esse essa esses essas isso aquele aquela aqueles aquelas aquilo
meu minha meus minhas teu tua teus tuas seu sua seus suas nosso nossa nossos nossas vosso vossa vossos vossas
eu tu ele ela nós vós eles elas você vocês me te se lhe lhes mim ti si comigo contigo consigo conosco
que quem qual quais cujo cuja cujos cujas onde quando como quanto quanta quantos quantas
ante após até com contra de desde em entre para perante por sem sob sobre trás
e nem ou mas porém contudo todavia porque pois se embora enquanto
todo toda todos todas cada algum alguma alguns algumas nenhum nenhuma outro outra outros outras
mesmo mesma mesmos mesmas tanto tanta tantos tantas vários várias
ser sou és é somos sois são era eras éramos éreis eram fui foste foi fomos fostes foram serei serás será
seremos sereis serão seria serias seríamos seríeis seriam seja sejas sejamos sejais sejam fosse fosses
fôssemos fôsseis fossem for fores formos fordes forem sendo sido
estar estou estás está estamos estais estão estava estavas estávamos estáveis estavam estive estiveste
esteve estivemos estivestes estiveram estarei estarás estará estaremos estareis estarão estaria estariam
esteja estejas estejamos estejam estivesse estivessem estiver estiverem estando
haver há havia haviam houve haverá haveria haja hajam houvesse houver havendo havido
"""

_IT = """
il lo la i gli le un uno una l al allo alla ai agli alle del dello della dei degli delle dal dallo dalla
dai dagli dalle nel nello nella nei negli nelle sul sullo sulla sui sugli sulle col coi
questo questa questi queste quello quella quelli quelle quel quei
mio mia miei mie tuo tua tuoi tue suo sua suoi sue nostro nostra nostri nostre vostro vostra vostri vostre loro
io tu lui lei egli ella esso essa noi voi essi esse mi ti si ci vi ne me te sé
che chi cui quale quali dove quando come quanto quanta quanti quante
a ad da di in con su per tra fra senza sopra sotto verso dopo prima contro
e ed o od né ma però perché poiché se anche mentre sebbene benché
tutto tutta tutti tutte ogni ciascuno ciascuna alcuno alcuna alcuni alcune nessuno nessuna
altro altra altri altre stesso stessa stessi stesse tanto tanta tanti tante
essere sono sei è siamo siete ero eri era eravamo eravate erano fui fosti fu fummo foste furono
sarò sarai sarà saremo sarete saranno sarei saresti sarebbe saremmo sareste sarebbero sia siano
fossi fosse fossimo fossero essendo
avere ho hai ha abbiamo avete hanno avevo avevi aveva avevamo avevate avevano ebbi avesti ebbe avemmo
aveste ebbero avrò avrai avrà avremo avrete avranno avrei avresti avrebbe avremmo avreste avrebbero
abbia abbiate abbiano avessi avesse avessimo avessero avendo avuto
"""

_DE = """
der die das den dem des ein eine einen einem einer eines kein keine keinen keinem keiner keines
dieser diese dieses diesen diesem jener jene jenes jenen jenem
mein meine meinen meinem meiner meines dein deine deinen deinem deiner deines sein seine seinen seinem
seiner seines ihr ihre ihren ihrem ihrer ihres unser unsere unseren unserem unserer euer eure euren eurem
ich du er sie es wir mich dich sich uns euch mir dir ihm ihn ihnen man
wer wen wem wessen was welcher welche welches welchen welchem wo wann wie warum dessen deren
an auf aus bei bis durch für gegen hinter in mit nach neben ohne seit über um unter von vor während
wegen zu zum zur zwischen im am ins ans vom beim
und oder aber denn sondern doch dass ob weil wenn als obwohl damit
alle alles aller allen allem jeder jede jedes jeden jedem mancher manche manches einige einiger andere anderen
sein bin bist ist sind seid war warst waren wart gewesen wäre wären sei seien
haben habe hast hat habt hatte hattest hatten hattet gehabt hätte hätten
werden werde wirst wird werdet wurde wurdest wurden wurdet geworden würde würden
"""

# pieces left when text.tokenize splits elisions at the apostrophe (l'homme -> l, homme; don't -> do, t)
_ELISIONS = {
    "fr": "l d j n s c m t qu jusqu lorsqu puisqu quoiqu",
    "en": "s t d ll re ve m don doesn didn isn aren wasn weren hasn haven hadn couldn wouldn shouldn mustn ain",
    "pt": "d",
    "it": "l d c m t v s un dell all dall nell sull coll quest quell",
    "de": "s",
}

FUNCTION_WORDS = {
    "es": frozenset(_ES.split()),
    "fr": frozenset(_FR.split()) | frozenset(_ELISIONS["fr"].split()),
    "en": frozenset(_EN.split()) | frozenset(_ELISIONS["en"].split()),
    "pt": frozenset(_PT.split()) | frozenset(_ELISIONS["pt"].split()),
    "it": frozenset(_IT.split()) | frozenset(_ELISIONS["it"].split()),
    "de": frozenset(_DE.split()) | frozenset(_ELISIONS["de"].split()),
}


def load_function_words(language: str = "fr", extra_words: Optional[Iterable[str]] = None,
                        custom_path: Optional[str] = None) -> set:
    """Function words of a language, plus extra words and an optional editable
    file (one word per line, '#' starts a comment). Unknown languages get an
    empty set, so every form stays active. """

    words = set(FUNCTION_WORDS.get(language, ()))
    if extra_words:
        words.update(str(word).strip().lower() for word in extra_words if str(word).strip())
    if custom_path:
        path = Path(custom_path)
        if path.is_file():
            with open(path, encoding="utf-8") as file_:
                for line in file_:
                    line = line.split("#", 1)[0].strip().lower()
                    if line:
                        words.add(line)
        else:
            logger.warning("Custom function words file not found: %s", custom_path)
    return words
