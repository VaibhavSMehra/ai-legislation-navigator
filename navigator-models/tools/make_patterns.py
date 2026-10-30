"""Generate ghost-ai-patterns.ttl: functional patterns, context cues and the
named-AI vocabulary. Edit the lists here, then rerun; the matcher reads the
generated Turtle, so the knowledge graph stays the single source of truth.

Named-AI terms: the Strong and Moderate terms of the AI Search Vocabulary,
sections 1-4 (core names, techniques, generative AI and synthetic content,
automated decisions). Sections 5-8 load the same way.
"""
import sys
from rdflib import Graph, Literal, Namespace, RDF, RDFS, XSD

GHOST = Namespace("https://navigator.example.org/ont/ghost-ai#")

# (id, function, signal, regex, example)
PATTERNS = [
    # Learns from data
    ("learns_from_data", "LearnsFromData", "Strong",
     r"\blearns?\s+from\s+(?:data|experience|examples|inputs?)\b", "a process that learns from data"),
    ("trained_on_data", "LearnsFromData", "Strong",
     r"\btrained\s+(?:on|using|with)\s+(?:data|datasets?|examples)\b", "a tool trained on data"),
    ("improves_with_data", "LearnsFromData", "Moderate",
     r"\bimproves?\s+(?:its\s+)?(?:performance|output|accuracy)\s+(?:over\s+time|with\s+(?:use|data)|based\s+on\s+(?:data|inputs?))", "improves its output over time"),
    ("derives_from_data", "LearnsFromData", "Moderate",
     r"\bderives?\s+(?:rules|patterns|models?)\s+from\s+data\b", "derives patterns from data"),
    ("uses_data_to", "LearnsFromData", "Moderate",
     r"\buses?\s+data\s+to\s+(?:make|generate|produce|infer|predict)", "uses data to make predictions"),
    # Generates content
    ("generates_content", "GeneratesContent", "Strong",
     r"\b(?:generates?|produces?|creates?)\s+(?:new\s+|realistic\s+|original\s+)?(?:text|images?|audio|video|content|media|depictions?|likeness(?:es)?)\b", "a system that generates images"),
    ("content_generated_by_machine", "GeneratesContent", "Strong",
     r"\b(?:text|images?|audio|video|content|media)\s*,?\s+(?:produced|generated|created)\s+(?:in\s+whole\s+or\s+in\s+part\s+)?by\s+(?:a|an)\s+(?:computer|computational|automated|software|machine)", "images produced by a computational process"),
    # Predictions or recommendations
    ("makes_predictions", "PredictsOrRecommends", "Strong",
     r"\b(?:makes?|generates?|produces?)\s+(?:predictions?|forecasts?|recommendations?|scores?|classifications?)\b", "makes predictions about an individual"),
    ("to_make_predictions", "PredictsOrRecommends", "Strong",
     r"\bto\s+(?:make\s+)?predict(?:ions?)?\b", "to make predictions"),
    ("ranks_individuals", "PredictsOrRecommends", "Moderate",
     r"\b(?:ranks?|scores?|classif(?:y|ies)|sorts?)\s+(?:applicants|individuals|persons|candidates|consumers|users|content)\b", "software that ranks applicants"),
    ("infers_from_input", "PredictsOrRecommends", "Strong",
     r"\binfers?\s+(?:from\s+(?:the\s+)?(?:input|data)|how\s+to\s+generate)", "infers from the input it receives"),
    # Makes or supports decisions
    ("used_to_decide", "MakesOrSupportsDecisions", "Moderate",
     r"\bused\s+to\s+(?:make|assist\s+in\s+making|support|inform)\s+(?:a\s+|an\s+)?(?:decision|determination)s?\b", "used to make a decision"),
    ("substantially_assists", "MakesOrSupportsDecisions", "Strong",
     r"\bsubstantially\s+(?:assists?|contributes?|factors?)\s+(?:in|to)\s+(?:making\s+)?(?:a\s+|an\s+)?(?:decision|determination)", "substantially assists in making a decision"),
    ("replaces_judgment", "MakesOrSupportsDecisions", "Strong",
     r"\b(?:replaces?|substitutes?\s+for)\s+(?:human\s+)?(?:judgment|discretion|decision-making|review)\b", "replaces human judgment"),
    ("eligibility_determination", "MakesOrSupportsDecisions", "Moderate",
     r"\b(?:determin(?:e|es|ing|ation\s+of))\s+(?:an?\s+individual'?s?\s+)?eligibility\b", "determines eligibility"),
    # Acts without human direction
    ("without_human", "ActsWithoutHumanDirection", "Strong",
     r"\bwithout\s+(?:meaningful\s+)?(?:human\s+)?(?:direction|intervention|oversight|involvement|review)\b", "acts without human intervention"),
    ("autonomous", "ActsWithoutHumanDirection", "Strong",
     r"\bautonomous(?:ly)?\b", "operates autonomously"),
    ("independent_of_human", "ActsWithoutHumanDirection", "Moderate",
     r"\b(?:operates?|acts?|functions?)\s+independently\s+of\s+(?:a\s+)?(?:human|person|operator)", "operates independently of a human"),
]

# (id, kind, regex)
CUES = [
    ("computational_process", "StrengtheningCue", r"\bcomputational\s+(?:process|system|method|tool|technique)"),
    ("machine_based", "StrengtheningCue", r"\bmachine-based\b"),
    ("software", "StrengtheningCue", r"\bsoftware\b"),
    ("automated_system", "StrengtheningCue", r"\bautomated\s+(?:system|process|tool|means|technology)"),
    ("digital_or_electronic_system", "StrengtheningCue", r"\b(?:digital|electronic)\s+(?:system|tool|process)"),
    ("input_output", "StrengtheningCue", r"\b(?:inputs?\s+it\s+receives|outputs?\s+such\s+as)\b"),
    ("actuarial", "WeakeningCue", r"\bactuarial\b"),
    ("statistical_sampling", "WeakeningCue", r"\bstatistical\s+sampling\b"),
    ("spreadsheet_calculator", "WeakeningCue", r"\b(?:spreadsheet|calculator)s?\b"),
    ("fixed_table", "WeakeningCue", r"\b(?:pricing|fee|rate|dosing)\s+(?:table|schedule)s?\b"),
    ("weather_census", "WeakeningCue", r"\b(?:weather|census|revenue)\s+(?:forecast|estimate|projection)s?\b"),
    ("human_decides", "WeakeningCue", r"\b(?:a|the)\s+(?:human|person|officer|employee)\s+(?:shall|must)\s+make\s+(?:the|each|any)\s+(?:final\s+)?(?:decision|determination)"),
]

# (id, signal, regex) -- Strong/Moderate named-AI terms, AI Search Vocabulary sections 1-4
NAMES = [
    ("artificial_intelligence", "Strong", r"\bartificial[\s-]intelligence\b"),
    ("ai_word", "Strong", r"(?-i:(?<![A-Za-z])(?:AI|A\.I\.)(?![A-Za-z]))"),
    ("ai_adjective", "Strong", r"(?-i:\bAI)-(?:enabled|powered|driven|based|assisted|generated)\b"),
    ("machine_intelligence", "Strong", r"\bmachine\s+intelligence\b"),
    ("intelligent_system", "Moderate", r"\bintelligent\s+(?:system|technology)\b"),
    ("cognitive_computing", "Moderate", r"\bcognitive\s+(?:computing|technology)\b"),
    ("augmented_intelligence", "Moderate", r"\baugmented\s+intelligence\b"),
    ("computational_intelligence", "Moderate", r"\bcomputational\s+intelligence\b"),
    ("machine_learning", "Strong", r"\bmachine[\s-]learning\b|(?-i:\bML\s+(?:model|system)s?\b)"),
    ("deep_learning", "Strong", r"\bdeep\s+learning\b"),
    ("neural_network", "Strong", r"\b(?:artificial\s+)?neural\s+network"),
    ("language_model", "Strong", r"\b(?:large\s+|foundation\s+)?language\s+models?\b"),
    ("nlp", "Strong", r"\bnatural\s+language\s+processing\b"),
    ("computer_vision", "Strong", r"\bcomputer\s+vision\b|\bimage\s+recognition\b"),
    ("speech_recognition", "Moderate", r"\b(?:speech|voice)\s+recognition\b"),
    ("reinforcement_learning", "Strong", r"\breinforcement\s+learning\b"),
    ("multimodal_model", "Strong", r"\bmultimodal\s+model"),
    ("transformer_model", "Moderate", r"\btransformer\s+model"),
    ("model_weights", "Moderate", r"\bmodel\s+weights\b|\btraining\s+run\b"),
    ("training_data", "Moderate", r"\btraining\s+data(?:set)?\b"),
    ("fine_tuning", "Moderate", r"\bfine-tun(?:ing|ed)\b"),
    ("predictive_model", "Moderate", r"\bpredictive\s+(?:model|analytics)\b"),
    ("generative", "Strong", r"\bgenerative\s+(?:artificial\s+intelligence|AI|model)\b|(?-i:\bGenAI\b)"),
    ("deepfake", "Strong", r"\bdeep[\s-]?fakes?\b"),
    ("synthetic_media", "Strong", r"\bsynthetic\s+(?:media|content|digital\s+content|image|audio|video|voice)"),
    ("digital_replica", "Strong", r"\bdigital\s+replica"),
    ("digitally_altered", "Moderate", r"\bdigitally\s+(?:altered|manipulated|created)\b"),
    ("materially_deceptive", "Strong", r"\bmaterially\s+deceptive\s+media\b"),
    ("manipulated_media", "Moderate", r"\b(?:manipulated|altered)\s+media\b"),
    ("computer_generated", "Moderate", r"\bcomputer-generated\b"),
    ("voice_clone", "Strong", r"\b(?:voice\s+clon(?:e|ing)|cloned\s+voice)\b"),
    ("digital_likeness", "Moderate", r"\bdigital\s+(?:likeness|depiction|forgery)\b"),
    ("watermark", "Moderate", r"\bwatermark|\b(?:latent|manifest)\s+disclosure\b"),
    ("provenance_data", "Moderate", r"\b(?:provenance\s+data|content\s+provenance|content\s+credentials)\b"),
    ("automated_decision", "Strong", r"\bautomated\s+(?:decision\s+(?:system|tool)|decision-making\s+technology|employment\s+decision\s+tool)\b"),
    ("automated_decision_making", "Moderate", r"\bautomated\s+(?:decision-making|processing)\b"),
    ("algorithmic", "Strong", r"\balgorithmic\s+(?:discrimination|bias|decision-making)\b"),
    ("algorithmic_system", "Moderate", r"\b(?:algorithmic\s+(?:system|tool|pricing)|covered\s+algorithm|surveillance\s+pricing|personalized\s+pricing|rent-setting\s+algorithm)\b"),
    ("profiling", "Moderate", r"\b(?:automated\s+)?profiling\b"),
    ("decision_support_tool", "Moderate", r"\b(?:clinical\s+)?decision\s+support\s+tool\b"),
    ("recommendation_system", "Moderate", r"\b(?:recommendation\s+system|recommender\s+algorithm|addictive\s+feed|content\s+moderation\s+algorithm)\b"),
    ("consequential_decision", "Moderate", r"\bconsequential\s+decision"),
]


def build(out_path):
    g = Graph()
    g.bind("ghost", GHOST)
    for pid, fn, sig, rx, ex in PATTERNS:
        s = GHOST["pattern_" + pid]
        g.add((s, RDF.type, GHOST.FunctionalPattern))
        g.add((s, GHOST.signalsFunction, GHOST[fn]))
        g.add((s, GHOST.hasSignal, GHOST[sig]))
        g.add((s, GHOST.regex, Literal(rx)))
        g.add((s, GHOST.example, Literal(ex)))
    for cid, kind, rx in CUES:
        s = GHOST["cue_" + cid]
        g.add((s, RDF.type, GHOST[kind]))
        g.add((s, GHOST.regex, Literal(rx)))
    for nid, sig, rx in NAMES:
        s = GHOST["name_" + nid]
        g.add((s, RDF.type, GHOST.NameTerm))
        g.add((s, GHOST.hasSignal, GHOST[sig]))
        g.add((s, GHOST.regex, Literal(rx)))
    header = ("# Ghost AI language model: patterns, context cues and named-AI vocabulary.\n"
              "# Generated by tools/make_patterns.py. Initial settings for testing; tuned\n"
              "# through accuracy testing and reviewer decisions.\n\n")
    with open(out_path, "w") as f:
        f.write(header + g.serialize(format="turtle"))
    print(f"{len(PATTERNS)} patterns, {len(CUES)} cues, {len(NAMES)} named-AI terms -> {out_path}")


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else "ghost-ai-patterns.ttl")
