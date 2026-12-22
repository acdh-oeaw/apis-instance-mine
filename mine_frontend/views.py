import datetime
import os
import re
from collections import Counter

import requests
from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.postgres.expressions import ArraySubquery
from django.db.models import (
    Case,
    CharField,
    Count,
    Exists,
    F,
    Func,
    OuterRef,
    Q,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Cast, Concat, Lower
from django.utils.decorators import method_decorator
from django.views import generic
from django.views.decorators.cache import cache_page
from django.views.generic.base import TemplateView
from django_tables2.views import SingleTableView

from apis_core.uris.models import Uri
from apis_ontology.models import (
    AusbildungAn,
    AutorVon,
    Bild,
    EhrentitelVonInstitution,
    ErwaehntIn,
    Fach,
    GeborenIn,
    GestorbenIn,
    Gewinnt,
    HaeltRedeBei,
    Institution,
    InstitutionHierarchie,
    Mitglied,
    NichtGewaehlt,
    OeawMitgliedschaft,
    Person,
    PositionAn,
    Preis,
    Werk,
    WirdVergebenVon,
    WissenschaftsaustauschIn,
)
from mine_frontend.filters import (
    beruf_institution,
    inst_ending,
    inst_starting,
    life_ending,
    life_starting,
    memb_ending,
    memb_starting,
    wahlvorschlag,
)
from mine_frontend.forms import InstitutionMainForm, MineMainform
from mine_frontend.mixins import FacetedSearchMixin
from mine_frontend.settings import (
    AKADEMIE_INST_ROOT,
    POSITIONEN_KURATOR,
    POSITIONEN_PRES,
)
from mine_frontend.tables import SearchResultInstitutionTable, SearchResultTable


def get_web_object_uri(uri_obj):
    def get_identifier(uri_obj):
        if "geschichtewiki" in uri_obj.uri:
            return uri_obj.uri.split("=")[-1]
        elif "parlament" in uri_obj.uri:
            match = re.search(r"PAD_(\d+)", uri_obj.uri)
            return match.group(1) if match else uri_obj.uri.split("/")[-1]
        elif "deutsche-biographie" in uri_obj.uri:
            match = re.search(r"/([0-9A-Z]+)\.html", uri_obj.uri)
            return match.group(1) if match else uri_obj.uri.split("/")[-1]
        else:
            return uri_obj.uri.split("/")[-1]

    return {
        "uri": uri_obj.uri,
        "kind": uri_obj.short_label,
        "identifier": get_identifier(uri_obj),
    }


class OEAWMemberDetailView(LoginRequiredMixin, generic.DetailView):
    # model = Person
    context_object_name = "oeaw_member"
    template_name = "mine_frontend/oeaw_member_detail.html"

    def get_queryset(self):
        return Person.objects_mine.filter(mitglied=True)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        membership_list = list(
            OeawMitgliedschaft.objects.filter(
                subj_object_id=self.object.id
            ).prefetch_related("obj", "vorgeschlagen_von")
        ) + list(
            NichtGewaehlt.objects.filter(
                subj_object_id=self.object.id
            ).prefetch_related("obj", "vorgeschlagen_von")
        )
        context["membership"] = sorted(
            membership_list,
            key=lambda obj: (
                getattr(obj, "beginn_date_sort", None)
                or getattr(obj, "datum_date_sort", None)
                or datetime.date.today()
            ),
        )
        context["membership_short"] = (
            OeawMitgliedschaft.objects.filter(subj_object_id=self.object.id)
            .exclude(beginn_typ="gewählt, nicht bestätigt")
            .prefetch_related("obj", "vorgeschlagen_von")
            .order_by("beginn_date_sort")
        )
        context["place_of_birth"] = GeborenIn.objects.filter(
            subj_object_id=self.object.id
        ).prefetch_related("obj")
        context["place_of_death"] = GestorbenIn.objects.filter(
            subj_object_id=self.object.id
        ).prefetch_related("obj")
        context["education"] = (
            AusbildungAn.objects.filter(subj_object_id=self.object.id)
            .select_related("fach")
            .prefetch_related("obj")
            .order_by(
                Case(When(typ="Schule", then=Value(0)), default=Value(1)),
                "beginn_date_sort",
            )
        )
        context["honour_titles"] = EhrentitelVonInstitution.objects.filter(
            subj_object_id=self.object.id
        ).prefetch_related("obj")
        inst_akad = Institution.objects.filter(pk=OuterRef("obj_object_id"))
        career = (
            PositionAn.objects.filter(subj_object_id=self.object.id)
            .select_related("fach")
            .annotate(
                _inst_akad=inst_akad.values("akademie_institution"),
                _inst_typ=inst_akad.values("typ"),
                _inst_name=Lower(inst_akad.values("label")),
                _sort_date=Case(
                    When(beginn_date_sort__isnull=False, then="beginn_date_sort"),
                    default="ende_date_sort",
                ),
            )
            .order_by("_sort_date")
            .prefetch_related("obj")
        )
        context["career"] = career.exclude(_inst_akad=True)
        context["career_akad"] = {}

        pres = career.exclude(_inst_akad=False).filter(
            position="Präsident(in)",
            _inst_name__in=[
                "gesamtakademie",
                "junge akademie",
                "junge kurie",
                "mathematisch-naturwissenschaftliche klasse",
                "philosophisch-historische klasse",
            ],
        )
        viz_pres = career.exclude(_inst_akad=False).filter(
            position="Vizepräsident(in)",
            _inst_name__in=[
                "gesamtakademie",
                "junge akademie",
                "junge kurie",
                "mathematisch-naturwissenschaftliche klasse",
                "philosophisch-historische klasse",
            ],
        )
        sek = career.exclude(_inst_akad=False).filter(
            position="Sekretär(in)",
            _inst_name__in=[
                "gesamtakademie",
                "junge akademie",
                "junge kurie",
                "mathematisch-naturwissenschaftliche klasse",
                "philosophisch-historische klasse",
            ],
        )
        gen_sek = career.exclude(_inst_akad=False).filter(
            position="Generalsekretär(in)",
            _inst_name__in=[
                "gesamtakademie",
                "junge akademie",
                "junge kurie",
                "mathematisch-naturwissenschaftliche klasse",
                "philosophisch-historische klasse",
            ],
        )
        class_func = career.filter(
            position__in=["Sekretär(in) Klasse", "Präsident(in) Klasse"]
        ).order_by("position")
        obm = career.exclude(_inst_akad=False).filter(
            position="Obmann/Obfrau (Kommission)"
        )
        kom_mitgl = career.exclude(_inst_akad=False).filter(
            position__in=["Kommissionsmitglied", "Mitglied"]
        )

        pos_other_inst = (
            career.exclude(_inst_akad=False)
            .exclude(position="Sekretär(in)")
            .exclude(position="Sekretär(in) Klasse")
            .exclude(position="Präsident(in)")
            .exclude(position="Präsident(in) Klasse")
            .exclude(position="Vizepräsident(in)")
            .exclude(position="Kommissionsmitglied")
            .exclude(position="Mitglied")
            .exclude(position="Obmann/Obfrau (Kommission)")
            .exclude(position="Delegierte(r)")
            .exclude(position="Generalsekretär(in)")
        )
        proposed_success = OeawMitgliedschaft.objects.filter(
            vorgeschlagen_von=self.object.id
        ).prefetch_related("obj", "subj")
        proposed_unsuccess = NichtGewaehlt.objects.filter(
            vorgeschlagen_von=self.object.id
        ).prefetch_related("obj", "subj")
        delegations = career.filter(_inst_typ="Delegation")

        if any(
            qs.exists()
            for qs in [
                pres,
                viz_pres,
                sek,
                gen_sek,
                obm,
                kom_mitgl,
                proposed_success,
                proposed_unsuccess,
                delegations,
                pos_other_inst,
            ]
        ):
            context["career_akad"] = {
                "pres": pres,
                "viz_pres": viz_pres,
                "sek": sek,
                "gen_sek": gen_sek,
                "obm": obm,
                "klasse_leitung": class_func,
                "kom_mitgl": kom_mitgl,
                "pos_other_inst": pos_other_inst,
                "proposed_success": proposed_success,
                "proposed_unsuccess": proposed_unsuccess,
                "delegations": delegations,
            }
        else:
            context["career_akad"] = False
        context["image"] = (
            Bild.objects.filter(  # pyright: ignore[reportAttributeAccessIssue]
                object_id=self.object.id
            )
            .order_by("art")
            .first()
        )
        context["reference_resources"] = [
            get_web_object_uri(x) for x in Uri.objects.filter(object_id=self.object.id)
        ]
        context["prizes"] = (
            Gewinnt.objects.filter(subj_object_id=self.object.id)
            .prefetch_related("obj")
            .order_by("datum_date_sort")
        )
        inst_member = Institution.objects.filter(pk=OuterRef("obj_object_id"))
        member = (
            Mitglied.objects.filter(subj_object_id=self.object.id)
            .annotate(
                _inst_kind=inst_member.values("typ"),
                _inst_label=inst_member.values("label"),
            )
            .order_by("beginn_date_sort")
            .prefetch_related("obj")
        )
        context["memb_akad"] = member.filter(_inst_kind="Akademie (Ausland)")
        context["nazi"] = member.filter(_inst_label__icontains="nationalsozialistisch")
        nekrolog = Werk.objects.filter(pk=OuterRef("obj_object_id"))
        aut_nekro_pre = (
            AutorVon.objects.filter(subj_object_id=self.object.id)
            .annotate(_title=nekrolog.values("titel"))
            .values("obj_object_id")
            .filter(_title__icontains="nekrolog")
        )
        context["nekrologe_verfasst"] = (
            ErwaehntIn.objects.filter(obj_object_id__in=aut_nekro_pre)
            .exclude(subj_object_id=self.object.id)
            .prefetch_related("subj", "obj")
        )
        own_nekro_pre = AutorVon.objects.filter(
            obj_object_id__in=ErwaehntIn.objects.filter(subj_object_id=self.object.id)
            .annotate(_title=nekrolog.values("titel"))
            .filter(_title__icontains="nekrolog")
            .values("obj_object_id")
        )
        if own_nekro_pre.exists():
            context["own_nekro"] = own_nekro_pre.prefetch_related("subj", "obj").first()
        context["speaches"] = HaeltRedeBei.objects.filter(
            subj_object_id=self.object.id
        ).prefetch_related("obj")
        context["entity_type"] = "person"

        return context


class OEAWInstitutionDetailView(LoginRequiredMixin, generic.DetailView):
    context_object_name = "oeaw_institution"
    template_name = "mine_frontend/oeaw_institution_detail.html"

    def get_queryset(self):
        return Institution.objects_mine.filter(akademie_institution=True)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        ids_akad = Institution.objects.filter(
            akademie_institution=True,
            label__in=AKADEMIE_INST_ROOT,
        ).values_list("id", flat=True)
        context["entity_type"] = "institution"
        context["branches"] = InstitutionHierarchie.objects.filter(
            Q(
                obj_object_id=self.object.id,
                relation="hat Untereinheit",
                subj_object_id__in=list(ids_akad),
            )
            | Q(
                subj_object_id=self.object.id,
                relation="ist Teil von",
                obj_object_id__in=list(ids_akad),
            )
        ).annotate(
            rel=Case(
                When(subj_object_id=self.object.id, then=Value("forward")),
                default=Value("reverse"),
            )
        )

        list_struc = [
            "hat Untereinheit",
            "eingegliedert in",
            "ist Teil von",
            "gliedert ein",
        ]
        context["structure"] = (
            InstitutionHierarchie.objects.filter(
                Q(
                    subj_object_id=self.object.id,
                )
                | Q(obj_object_id=self.object.id),
                relation__in=list_struc,
            )
            .annotate(
                rel=Case(
                    When(subj_object_id=self.object.id, then=F("relation")),
                    default=F("relation_reverse"),
                ),
                obj_id=Case(
                    When(subj_object_id=self.object.id, then=F("obj_object_id")),
                    default=F("subj_object_id"),
                ),
                obj_label=Case(
                    When(
                        subj_object_id=self.object.id,
                        then=Subquery(
                            Institution.objects.filter(
                                pk=OuterRef("obj_object_id")
                            ).values("label")[:1]
                        ),
                    ),
                    default=Subquery(
                        Institution.objects.filter(
                            pk=OuterRef("subj_object_id")
                        ).values("label")[:1]
                    ),
                ),
            )
            .exclude(subj_object_id__in=ids_akad)
            .exclude(obj_object_id__in=ids_akad)
            .order_by("beginn_date_sort")
        )
        suc_pre_lst = [
            "umbenannt von",
            "zusammengelegt mit",
            "ist Vorgänger von",
            "umgewandelt von",
        ]
        suc_pre_lst_rev = ["umbenannt in", "ist Nachfolger von", "umgewandelt in"]
        suc_pre_qs = (
            InstitutionHierarchie.objects.filter(
                Q(subj_object_id=self.object.id) | Q(obj_object_id=self.object.id),
                relation__in=suc_pre_lst + suc_pre_lst_rev,
            )
            .annotate(
                rel=Case(
                    When(
                        subj_object_id=self.object.id,
                        relation__in=suc_pre_lst,
                        then=F("relation"),
                    ),
                    When(
                        obj_object_id=self.object.id,
                        relation__in=suc_pre_lst_rev,
                        then=F("relation"),
                    ),
                    default=F("relation_reverse"),
                ),
                rel_kind=Case(
                    When(
                        subj_object_id=self.object.id,
                        relation__in=suc_pre_lst,
                        then=Value("predecessor"),
                    ),
                    When(
                        obj_object_id=self.object.id,
                        relation__in=suc_pre_lst_rev,
                        then=Value("predecessor"),
                    ),
                    default=Value("successor"),
                ),
                obj_id=Case(
                    When(subj_object_id=self.object.id, then=F("obj_object_id")),
                    default=F("subj_object_id"),
                ),
                obj_label=Case(
                    When(
                        subj_object_id=self.object.id,
                        then=Subquery(
                            Institution.objects.filter(
                                pk=OuterRef("obj_object_id")
                            ).values("label")[:1]
                        ),
                    ),
                    default=Subquery(
                        Institution.objects.filter(
                            pk=OuterRef("subj_object_id")
                        ).values("label")[:1]
                    ),
                ),
            )
            .exclude(obj_object_id__in=ids_akad)
        )

        context["predecessors"] = suc_pre_qs.filter(rel_kind="predecessor").order_by(
            "beginn_date_sort"
        )
        context["successors"] = suc_pre_qs.filter(rel_kind="successor").order_by(
            "beginn_date_sort"
        )
        context["leaders"] = PositionAn.objects.filter(
            obj_object_id=self.object.id,
            position__in=[
                "Obmann/Obfrau (Kommission)",
                "Direktor(in)",
                "Direktor(in) (Institut/Forschungstelle)",
                "Vorsitzende(r)",
                "Institutsdirektor(in)",
                "interimistischer Leiter",
                "kommissarische(r) Leiter(in)",
            ],
        ).order_by("beginn_date_sort")
        context["deputies"] = PositionAn.objects.filter(
            obj_object_id=self.object.id,
            position__in=[
                "1. Stellvertreter(in)",
                "2. Stellvertreter(in)",
                "Obmann/Obfrau-Stellvertreter(in)",
                "stv. Leiter(in)",
                "stv. Direktor(in)",
            ],
        ).order_by("beginn_date_sort")
        context["members"] = PositionAn.objects.filter(
            obj_object_id=self.object.id,
            position__in=["Kommissionsmitglied", "Delegierte(r)", "Mitglied"],
        ).order_by("beginn_date_sort")
        return context


class OEAWPrizeDetailView(LoginRequiredMixin, generic.DetailView):
    context_object_name = "oeaw_prize"
    template_name = "mine_frontend/oeaw_prize_detail.html"

    def get_queryset(self):
        return Preis.objects.filter(academy_prize=True)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["entity_type"] = "institution"
        context["laureates"] = Gewinnt.objects.filter(
            obj_object_id=self.object.id,
        ).order_by("datum_date_sort")
        context["awarded_by"] = WirdVergebenVon.objects.filter(
            subj_object_id=self.object.id
        ).order_by("beginn_date_sort")
        return context


class IndexView(LoginRequiredMixin, TemplateView):
    model = Person
    template_name = "mine_frontend/index.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["search_form"] = MineMainform()
        context["form_membership_end_date"] = datetime.date.today().year
        context["form_membership_start_date"] = 1847
        context["form_life_end_date"] = datetime.date.today().year
        earliest_birth = (
            Person.objects_mine.filter(mitglied=True)
            .order_by("date_of_birth_date_from")
            .first()
        )
        dob = getattr(earliest_birth, "date_of_birth_date_from", None)
        context["form_life_start_date"] = dob.strftime("%Y") if dob else "1700"
        return context


class InstitutionIndexView(LoginRequiredMixin, TemplateView):
    model = Institution
    template_name = "mine_frontend/index_institution.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["search_form"] = InstitutionMainForm()
        earliest_beginn = (
            Institution.objects_mine.filter(akademie_institution=True)
            .exclude(beginn_date_from__isnull=True)
            .order_by("beginn_date_from")
            .values_list("beginn_date_from", flat=True)
            .first()
        )
        context["form_inst_start_date"] = (
            earliest_beginn.year if earliest_beginn else 1847
        )
        context["form_inst_end_date"] = datetime.date.today().year
        return context


def oestat_label(field):
    """ÖSTAT code "Physik, Astronomie (1030)" -> "Physik, Astronomie".

    The Cast keeps it varchar (regexp_replace returns text), so arrays of it
    stay varchar[] and the array __contains filter still type-matches.
    """
    return Cast(
        Func(F(field), Value(r" \([0-9]+\)$"), Value(""), function="regexp_replace"),
        output_field=CharField(),
    )


# Facet counters: one join + GROUP BY on the relation table instead of a
# per-person ArraySubquery that is unnested and counted.
def relation_counter(model, value_field, **filters):
    def count(person_pks):
        return (
            model.objects.filter(subj_object_id__in=person_pks, **filters)
            .values(value=F(value_field))
            .annotate(count=Count("subj_object_id", distinct=True))
            .order_by("-count", "value")
        )

    return count


def faecher_counter(person_pks):
    """Persons per Fach, over Ausbildung and Position; empty labels dropped."""
    rows = set()
    for model in (AusbildungAn, PositionAn):
        rows.update(
            model.objects.filter(subj_object_id__in=person_pks)
            .annotate(value=oestat_label("fach__oestat"))
            .values_list("value", "subj_object_id")
        )
    counts = Counter(value for value, _ in rows if value)
    rows = [{"value": v, "count": n} for v, n in counts.items()]
    return sorted(rows, key=lambda r: (-r["count"], r["value"]))


class PersonResultsView(FacetedSearchMixin, LoginRequiredMixin, SingleTableView):
    table_class = SearchResultTable
    template_name = "mine_frontend/search_result.html"

    facet_fields = {
        "klasse": {
            "label": "Klasse",
            "field": "klasse",
            "lookup": "exact",
            "lookups": [("exact", "klasse")],
            "type": "choice",
        },
        "membership": {
            "label": "Mitgliedschaft",
            "field": "memberships",
            "lookup": "exact",
            "type": "array",
            "count": relation_counter(OeawMitgliedschaft, "mitgliedschaft"),
        },
        "acad_func": {
            "label": "Funktionen im Präsidium",
            "field": "acad_func",
            "lookup": "exact",
            "type": "array",
            # must match func_presidium in get_base_queryset
            "count": relation_counter(
                PositionAn,
                "position",
                position__in=POSITIONEN_PRES,
                obj_object_id__in=Institution.objects.filter(typ="Klasse").values("pk"),
            ),
        },
        "kurator_func": {
            "label": "Kurator-Funktionen",
            "field": "kurator_func",
            "lookup": "exact",
            "type": "array",
            # must match kurator_func in get_base_queryset
            "count": relation_counter(
                PositionAn,
                "position",
                position__in=POSITIONEN_KURATOR,
                obj_object_id__in=Institution.objects.filter(
                    akademie_institution=True
                ).values("pk"),
            ),
        },
        "gender": {
            "label": "Geschlecht",
            "field": "gender",
            "lookup": "exact",
            "type": "choice",
        },
        "faecher": {
            "label": "Fach",
            "lookups": [("exact", "faecher_position"), ("exact", "faecher_ausbildung")],
            "type": "array",
            "count": faecher_counter,
        },
        "profession": {
            "label": "Beruf",
            "field": "beruf__name",
            "lookup": "exact",
            "type": "choice",
        },
    }

    filter_fields = {
        "suche": {
            "label": "Suche",
            "param": "q",
            "lookups": [
                ("unaccent__icontains", "search_labels"),
            ],
            "type": "text",
        },
        "vorschlagende": {
            "label": "Vorschlagende",
            "param": "wahl_person",
            "filter_func": wahlvorschlag,
            "type": "array",
            "model_resolve": "person",
        },
        "erfolgreich": {
            "label": "Wahlerfolg",
            "param": "wahl_erfolg",
            "type": "text",
        },
        "institute": {
            "label": "ÖAW Institute",
            "param": "akademiefunktionen",
            "lookups": [
                (
                    "exact",
                    "institute",
                ),
            ],
            "type": "array",
            "model_resolve": "institution",
        },
        "geburtsort": {
            "label": "Geburtsort",
            "param": "geburtsort",
            "lookups": [
                (
                    "exact",
                    "geburtsorte",
                ),
            ],
            "type": "array",
            "model_resolve": "ort",
        },
        "sterbeort": {
            "label": "Sterbesort",
            "param": "sterbeort",
            "lookups": [
                (
                    "exact",
                    "sterbeorte",
                ),
            ],
            "type": "array",
            "model_resolve": "ort",
        },
        "ausbildunginst": {
            "label": "Ausbildung an (Universitäten)",
            "param": "ausbildunginst",
            "lookups": [
                (
                    "exact",
                    "ausbildunginst",
                ),
            ],
            "type": "array",
            "model_resolve": "institution",
        },
        "berufinst": {
            "label": "Position an",
            "param": "beruf_institution",
            "filter_func": beruf_institution,
            "model_resolve": "institution",
        },
        "berufpos": {
            "label": "Beruf Position",
            "param": "beruf_position",
            "filter_func": beruf_institution,
        },
        "memb_min": {
            "label": "Mitgliedschaft ab",
            "param": "start_date_form",
            "filter_func": memb_starting,
            "type": "text",
        },
        "memb_min_excl": {
            "label": "Mitgliedschaft ab ausschließend",
            "param": "start_date_form_exclusive",
            "type": "text",
        },
        "memb_max": {
            "label": "Mitgliedschaft bis",
            "param": "end_date_form",
            "filter_func": memb_ending,
            "type": "text",
        },
        "memb_max_excl": {
            "label": "Mitgliedschaft bis ausschließend",
            "param": "end_date_form_exclusive",
            "type": "text",
        },
        "life_min": {
            "label": "Leben ab",
            "param": "start_date_life_form",
            "filter_func": life_starting,
            "type": "text",
        },
        "life_min_excl": {
            "label": "Leben ab ausschließend",
            "param": "start_date_life_form_exclusive",
            "type": "text",
        },
        "life_max": {
            "label": "Leben bis",
            "param": "end_date_life_form",
            "filter_func": life_ending,
            "type": "text",
        },
        "life_max_excl": {
            "label": "Leben bis ausschließend",
            "param": "end_date_life_form_exclusive",
            "type": "text",
        },
        "memb_nsdap": {
            "label": "Mitglied der NSDAP",
            "param": "memb_nsdap",
            "lookups": [("bool", "nsdap")],
            "type": "bool",
        },
        "nobelpreis": {
            "label": "Nobelpreis erhalten",
            "param": "nobelpreis",
            "lookups": [("bool", "nobelpreis")],
            "type": "bool",
        },
        "ehrenzeichen": {
            "label": "Österreichisches Ehrenzeichen für Wissenschaft und Kunst erhalten",
            "param": "ehrenzeichen",
            "lookups": [("bool", "ehrenzeichen")],
            "type": "bool",
        },
        "akademiepreise": {
            "label": "Akademiepreise erhalten",
            "param": "akademiepreise",
            "lookups": [
                (
                    "exact",
                    "akademiepreise",
                ),
            ],
            "type": "array",
            "model_resolve": "preis",
        },
        "wiss_austausch": {
            "label": "Wissenschaftsaustausch in",
            "param": "wiss_austausch",
            "lookups": [
                (
                    "exact",
                    "wiss_austausch",
                ),
            ],
            "type": "array",
            "model_resolve": "ort",
        },
    }

    def get_base_queryset(self):
        """Get base queryset before any filtering"""
        memb = (
            OeawMitgliedschaft.objects.filter(subj_object_id=OuterRef("id"))
            .values("mitgliedschaft")
            .distinct()
        )
        memb_dates = OeawMitgliedschaft.objects.filter(subj_object_id=OuterRef("id"))
        klasse_ids = Institution.objects.filter(typ="Klasse").values("pk")
        insts_academy = Institution.objects.filter(akademie_institution=True).values(
            "pk"
        )
        func_presidium = (
            PositionAn.objects.filter(
                subj_object_id=OuterRef("id"),
                position__in=POSITIONEN_PRES,
                obj_object_id__in=klasse_ids,
            )
            .values_list("position")
            .distinct()
        )
        insts = (
            PositionAn.objects.filter(
                subj_object_id=OuterRef("id"), obj_object_id__in=insts_academy
            )
            .values_list("obj_object_id", flat=True)
            .distinct()
        )
        kurator_func = (
            PositionAn.objects.filter(
                subj_object_id=OuterRef("id"),
                position__in=POSITIONEN_KURATOR,
                obj_object_id__in=insts_academy,
            )
            .values_list("position")
            .distinct()
        )
        geburts_orte = GeborenIn.objects.filter(
            subj_object_id=OuterRef("id")
        ).values_list("obj_object_id", flat=True)
        sterbe_orte = GestorbenIn.objects.filter(
            subj_object_id=OuterRef("id")
        ).values_list("obj_object_id", flat=True)
        ausbildung_inst = AusbildungAn.objects.filter(
            subj_object_id=OuterRef("id"),
            typ__in=["Studium", "Promotion", "Habilitation"],
        ).values_list("obj_object_id", flat=True)
        nsdap_id = Institution.objects.filter(
            label="Nationalsozialistische Deutsche Arbeiterpartei"
        ).values_list("id", flat=True)
        memb_nsdap = Mitglied.objects.filter(
            subj_object_id=OuterRef("id"), obj_object_id=Subquery(nsdap_id[:1])
        )
        nobel_p = Preis.objects.filter(
            name__in=[
                "Nobelpreis für Chemie",
                "Nobelpreis für Physik",
                "Nobelpreis für Physiologie oder Medizin",
                "Alfred-Nobel-Gedächtnispreis für Wirtschaftswissenschaften",
                "Nobelpreis für Literatur",
                "Friedensnobelpreis",
            ]
        ).values_list("id", flat=True)
        nobelpreis = Gewinnt.objects.filter(
            subj_object_id=OuterRef("pk"), obj_object_id__in=nobel_p
        )
        # Österreichisches Ehrenzeichen für Wissenschaft und Kunst
        ehrenzeichen = Gewinnt.objects.filter(
            subj_object_id=OuterRef("pk"), obj_object_id=174
        )
        akademiepreise = Preis.objects.filter(academy_prize=True).values_list(
            "id", flat=True
        )
        akadp_won = Gewinnt.objects.filter(
            subj_object_id=OuterRef("pk"), obj_object_id__in=akademiepreise
        ).values_list("obj_object_id", flat=True)
        wiss_austausch = WissenschaftsaustauschIn.objects.filter(
            subj_object_id=OuterRef("pk")
        ).values_list("obj_object_id", flat=True)

        # clean ÖSTAT labels so facet value, URL parameter and the array
        # __contains filter stay in sync with faecher_counter
        oestat_fach = (
            Fach.objects.filter(pk=OuterRef("fach_id"))
            .annotate(fach_label_clean=oestat_label("oestat"))
            .values("fach_label_clean")
        )

        fach_ausbildung = (
            AusbildungAn.objects.filter(subj_object_id=OuterRef("pk"))
            .annotate(fach_label=Subquery(oestat_fach[:1]))
            .values("fach_label")
        )
        fach_position = (
            PositionAn.objects.filter(subj_object_id=OuterRef("pk"))
            .annotate(fach_label=Subquery(oestat_fach[:1]))
            .values("fach_label")
        )

        p = Person.objects_mine.filter(
            mitglied=True,
        ).annotate(
            memberships=ArraySubquery(memb),
            acad_func=ArraySubquery(func_presidium),
            kurator_func=ArraySubquery(kurator_func),
            search_labels=Concat("forename", Value(" "), "surname"),
            institute=ArraySubquery(insts),
            geburtsorte=ArraySubquery(geburts_orte),
            faecher_ausbildung=ArraySubquery(fach_ausbildung),
            faecher_position=ArraySubquery(fach_position),
            sterbeorte=ArraySubquery(sterbe_orte),
            ausbildunginst=ArraySubquery(ausbildung_inst),
            min_date_memb=Subquery(
                memb_dates.order_by("beginn_date_from").values("beginn_date_from")[:1]
            ),
            max_date_memb=Subquery(
                memb_dates.order_by("-ende_date_to").values("ende_date_to")[:1]
            ),
            nsdap=Case(
                When(Exists(memb_nsdap), then=Value(True)), default=Value(False)
            ),
            nobelpreis=Case(
                When(Exists(nobelpreis), then=Value(True)), default=Value(False)
            ),
            ehrenzeichen=Case(
                When(Exists(ehrenzeichen), then=Value(True)), default=Value(False)
            ),
            akademiepreise=ArraySubquery(akadp_won),
            wiss_austausch=ArraySubquery(wiss_austausch),
        )
        return p

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["total_counts"] = context["table"].paginator.count
        return context

    def get_queryset(self):
        """Get the final filtered queryset for the table"""
        qs = self.get_base_queryset()

        qs = self.apply_non_facet_filters(qs)

        qs = self.apply_facet_filters_except(qs)
        return qs


class InstitutionResultsView(FacetedSearchMixin, LoginRequiredMixin, SingleTableView):
    table_class = SearchResultInstitutionTable
    template_name = "mine_frontend/search_result.html"

    facet_fields = {
        "klasse": {
            "label": "Klasse",
            "field": "klasse_label",
            "lookup": "exact",
            "type": "choice",
        },
        "typ": {
            "label": "Art",
            "field": "typ",
            "lookup": "exact",
            "type": "choice",
        },
    }

    filter_fields = {
        "suche": {
            "label": "Suche",
            "field": "label",
            "param": "q",
            "lookup": "unaccent__icontains",
            "type": "text",
        },
        "inst_min": {
            "label": "Institution bestand ab",
            "param": "start_date_inst",
            "filter_func": inst_starting,
            "type": "text",
        },
        "inst_max": {
            "label": "Institution bestand bis",
            "param": "end_date_inst",
            "filter_func": inst_ending,
            "type": "text",
        },
    }

    def get_base_queryset(self):
        """Get base queryset before any filtering"""
        klasse_ids = Institution.objects.filter(typ="Klasse").values_list(
            "id", flat=True
        )

        klasse_relation = (
            InstitutionHierarchie.objects.filter(
                Q(subj_object_id__in=klasse_ids, obj_object_id=OuterRef("pk"))
                | Q(obj_object_id__in=klasse_ids, subj_object_id=OuterRef("pk"))
            )
            .annotate(
                klasse_id=Case(
                    When(subj_object_id__in=klasse_ids, then=F("subj_object_id")),
                    default=F("obj_object_id"),
                )
            )
            .values("klasse_id")[:1]
        )

        return (
            Institution.objects_mine.filter(akademie_institution=True)
            .exclude(typ="Preis")
            .annotate(
                klasse_id=Subquery(klasse_relation),
                klasse_label=Subquery(
                    Institution.objects.filter(pk=OuterRef("klasse_id")).values(
                        "label"
                    )[:1]
                ),
            )
        )

    def get_queryset(self):
        """Get the final filtered queryset for the table"""
        qs = self.get_base_queryset()

        qs = self.apply_non_facet_filters(qs)

        qs = self.apply_facet_filters_except(qs)

        return qs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["css_postfix"] = "-institutions"
        context["total_counts"] = context["table"].paginator.count
        return context


@method_decorator(cache_page(60 * 5), name="dispatch")
class Imprint(TemplateView):
    template_name = "mine_frontend/imprint.html"

    def get_context_data(self) -> str:
        ctx = super().get_context_data()
        base_url = getattr(
            settings, "ACDH_IMPRINT_URL", "https://imprint.acdh.oeaw.ac.at/"
        )
        redmine_id = getattr(settings, "REDMINE_ID", os.getenv("SERVICE_ID", "26962"))
        lang = self.request.LANGUAGE_CODE.split("-")[0]

        r = requests.get(f"{base_url}{redmine_id}", params={"locale": lang})

        if r and redmine_id:
            ctx["imprint"] = r.text
        else:
            ctx["imprint"] = """
            One of our services is currently not available. Please try it later or write
            an email to acdh@oeaw.ac.at; if you are service provider, make sure that you
            provided ACDH_IMPRINT_URL and REDMINE_ID.
            """
        return ctx
