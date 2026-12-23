"""Labels that say what part a party plays in a document, not who it is (D481).

Court files and contracts call the parties "the Plaintiff", "Defendant by Counterclaim", "the
proposed Garnishee" or "the Landlord", and an extraction sometimes records such a label as another
name of the company or person. It is true in that one document only: the next lawsuit has a
plaintiff of its own. Matched as a name, it joins two unrelated parties, and since the survivor
keeps the label, every later document that uses it joins them too.

`is_role_label` is true only when every word of a name is a party word or a word that qualifies
one ("by", "proposed", "third"), with at least one party word, so a label with a company's name in
it ("Acme Ltd. (Defendant)") is still a name.
"""
from __future__ import annotations

import re

from watchdog.pipeline.entity_norm import fold_text

# English and French, singular and without accents; a plural "s" is dropped before the look-up.
_PARTIES = frozenset("""
plaintiff defendant applicant respondent petitioner appellant appellee complainant claimant
counterclaimant crossclaimant codefendant coplaintiff intervenor intervener garnishee garnishor
creditor debtor bankrupt receiver trustee accused affiant deponent declarant witness party partie
landlord tenant lessor lessee sublessor sublessee licensor licensee mortgagor mortgagee guarantor
vendor purchaser buyer seller borrower lender assignor assignee transferor transferee indemnitor
indemnitee insured insurer employer employee contractor subcontractor host company
demandeur demanderesse defendeur defenderesse requerant requerante intime intimee appelant
appelante intervenant intervenante plaignant plaignante creancier creanciere debiteur debitrice
saisi saisie mis mise locateur locataire vendeur acheteur emprunteur preteur
""".split())
_QUALIFIERS = frozenset("""
the a an of by to in on and or for under as said other another any all
first second third fourth fifth proposed intended moving responding opposing original initial
main principal lead co cross counter counterclaim crossclaim claim action appeal motion application
joint individual corporate representative class judgment judgement execution secured unsecured
petitioning added former alleged interim manager bankruptcy no number
le la les l un une de du des d au aux et ou par en cause tiers tierce reconventionnel
reconventionnelle demande principale propose proposee jugement
""".split())


def is_role_label(name: str) -> bool:
    """Whether `name` is only a party's role ("Third Party Defendant", "the Creditor")."""
    text = re.sub(r"['’]s\b", "", fold_text(name or ""))
    words = [w for w in re.split(r"[^\w]+|_", text) if w]
    party = False
    for w in words:
        if w in _PARTIES or w.endswith("s") and w[:-1] in _PARTIES or w in ("parties", "companies"):
            party = True
        elif not (w in _QUALIFIERS or w.isdigit() or len(w) == 1):
            return False
    return party


def without_role_labels(names) -> list[str]:
    """`names` without the ones that are only a role."""
    return [n for n in names or [] if not is_role_label(n)]
