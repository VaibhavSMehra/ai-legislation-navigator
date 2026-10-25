# AI search vocabulary

Generated from `AI Legislation Navigator - AI Search Vocabulary V3.3.1.docx` (sha256 b43df0b44f63) by `scripts/slice_prep.py vocabulary`. Edit the document, not this file.

Signal: **Strong** flags a provision alone; **Moderate** needs a second term or the bill's definitions; **Context** counts only beside a Strong or Moderate term in the same section; **Watch** is a common false positive and never counts alone.

`In scan` lists the `config/terms.yaml` terms that already match a variant; blank means our current candidate scan would not find it.

## 1. Core names for AI

| Term | Variants | Relation | Signal | In scan | Notes |
|---|---|---|---|---|---|
| artificial intelligence | artificial intelligence | Same as | Strong | artificial intelligence | The anchor term; also "artificial-intelligence" |
| AI / A.I. | AI; A.I | Same as | Strong | AI | Match as a whole word only (see section 9) |
| artificial intelligence system / AI system | artificial intelligence system; AI system | Same as | Strong | AI, artificial intelligence | Most common defined term in state bills |
| artificial intelligence technology / AI technology | artificial intelligence technology; AI technology | Same as | Strong | AI, artificial intelligence |  |
| artificial intelligence model / AI model | artificial intelligence model; AI model | Same as | Strong | AI, artificial intelligence |  |
| artificial intelligence tool / AI tool | artificial intelligence tool; AI tool | Same as | Strong | AI, artificial intelligence |  |
| AI application / AI product / AI service / AI software | AI application; AI product; AI service; AI software | Same as | Strong | AI |  |
| AI-enabled, AI-powered, AI-driven, AI-based, AI-assisted | AI-enabled; AI-powered; AI-driven; AI-based; AI-assisted | Same as | Strong | AI | Adjective forms attached to another noun ("AI-enabled device") |
| AI-generated | AI-generated | Same as | Strong | AI | Also points to section 3 (synthetic content) |
| machine intelligence | machine intelligence | Same as | Strong |  | Older and federal usage |
| intelligent system / intelligent technology | intelligent system; intelligent technology | Same as | Moderate |  | Also used for non-AI "smart" systems |
| cognitive computing / cognitive technology | cognitive computing; cognitive technology | Same as | Moderate |  | Older vendor term |
| augmented intelligence | augmented intelligence | Same as | Moderate |  | Used in medicine ("augmented intelligence in health care") |
| computational intelligence | computational intelligence | Same as | Moderate |  | Rare in legislation |
| emerging technology / advanced technology | emerging technology; advanced technology | Broader | Context |  | Often the bill title when AI sits inside a broader bill |

## 2. Technique terms: machine learning and models

| Term | Variants | Relation | Signal | In scan | Notes |
|---|---|---|---|---|---|
| machine learning / ML | machine learning; ML | Narrower | Strong | machine learning | "ML" alone also means milliliter; match "ML" only beside "model" or "system" |
| deep learning | deep learning | Narrower | Strong |  |  |
| neural network / artificial neural network | neural network; artificial neural network | Narrower | Strong | neural network | Not "neural data" (see section 9) |
| large language model / LLM | large language model; LLM | Narrower | Strong | large language model | "LLM" alone also means the law degree; check context |
| language model / foundation language model | language model; foundation language model | Narrower | Strong |  |  |
| natural language processing / NLP | natural language processing; NLP | Narrower | Strong |  |  |
| computer vision / image recognition | computer vision; image recognition | Narrower | Strong |  |  |
| speech recognition / voice recognition | speech recognition; voice recognition | Narrower | Moderate |  | Older dictation systems also qualify |
| reinforcement learning | reinforcement learning | Narrower | Strong |  |  |
| multimodal model | multimodal model | Narrower | Strong |  |  |
| transformer model | transformer model | Narrower | Moderate |  | "Transformer" alone is electrical equipment |
| model weights / parameters / training run | model weights; parameters; training run | Related | Moderate |  | Common in frontier-model bills (section 5) |
| training data / training dataset | training data; training dataset | Related | Moderate |  | Also used in copyright and data-transparency bills |
| fine-tuning / fine-tuned model | fine-tuning; fine-tuned model | Related | Moderate |  |  |
| inference (computing sense) | inference | Related | Watch |  | Legal "inference" is far more common |
| predictive model / predictive analytics | predictive model; predictive analytics | Broader | Moderate |  | Includes plain statistics |
| statistical model / statistical modeling | statistical model; statistical modeling | Broader | Context |  | Includes actuarial tables and scoring |
| data analytics / big data | data analytics; big data | Broader | Context |  |  |
| expert system / rules-based system | expert system; rules-based system | Broader | Context |  | Some definitions include them, most exclude them |

## 3. Generative AI and synthetic content

| Term | Variants | Relation | Signal | In scan | Notes |
|---|---|---|---|---|---|
| generative artificial intelligence / generative AI / GenAI | generative artificial intelligence; generative AI; GenAI | Narrower | Strong | AI, artificial intelligence, generative | California SB 574 uses this in the body, not the title |
| generative AI system / generative model | generative AI system; generative model | Narrower | Strong | AI, generative |  |
| deepfake / deep fake / deep-fake | deepfake; deep fake; deep-fake | Narrower | Strong | deepfake |  |
| synthetic media / synthetic content / synthetic digital content | synthetic media; synthetic content; synthetic digital content | Narrower | Strong | synthetic media |  |
| synthetic image, synthetic audio, synthetic video, synthetic voice | synthetic image; synthetic audio; synthetic video; synthetic voice | Narrower | Strong |  |  |
| digital replica | digital replica | Narrower | Strong | digital replica | Likeness and right-of-publicity bills |
| digitally altered / digitally manipulated / digitally created | digitally altered; digitally manipulated; digitally created | Narrower | Moderate |  | Also covers ordinary photo editing |
| materially deceptive media / deceptive and fraudulent deepfake | materially deceptive media; deceptive and fraudulent deepfake | Narrower | Strong | deepfake | Election bills |
| synthetic political advertisement / AI-generated political ad | synthetic political advertisement; AI-generated political ad | Narrower | Strong | AI | Election bills |
| manipulated media / altered media | manipulated media; altered media | Narrower | Moderate |  |  |
| computer-generated (image, depiction, material) | computer-generated | Narrower | Moderate |  | Child-protection bills: "computer-generated child sexual abuse material" |
| voice clone / voice cloning / cloned voice | voice clone; voice cloning; cloned voice | Narrower | Strong |  |  |
| digital likeness / digital depiction / digital forgery | digital likeness; digital depiction; digital forgery | Narrower | Moderate |  |  |
| AI-generated content / AI-generated material | AI-generated content; AI-generated material | Narrower | Strong | AI |  |
| watermark / latent disclosure / manifest disclosure | watermark; latent disclosure; manifest disclosure | Related | Moderate |  | Disclosure requirements for AI output |
| provenance data / content provenance / content credentials | provenance data; content provenance; content credentials | Related | Moderate |  |  |
| AI detection tool | AI detection tool | Related | Strong | AI |  |
| simulated (person, voice, likeness) | simulated | Related | Context |  |  |
| likeness / voice / image of an individual | likeness; voice; image of an individual | Related | Context |  | Strong only beside one of the terms above |

## 4. Automated decisions and algorithms

| Term | Variants | Relation | Signal | In scan | Notes |
|---|---|---|---|---|---|
| automated decision system / ADS | automated decision system; ADS | Broader | Strong | automated decision | Usually defined to include machine learning and AI |
| automated decision tool | automated decision tool | Broader | Strong | automated decision |  |
| automated decision-making technology / ADMT | automated decision-making technology; ADMT | Broader | Strong | automated decision | California privacy regulation term |
| automated employment decision tool / AEDT | automated employment decision tool; AEDT | Broader | Strong |  | New York City Local Law 144 (hiring) |
| automated decision-making / automated processing | automated decision-making; automated processing | Broader | Moderate | automated decision | Privacy-law term; may cover simple automation |
| high-risk artificial intelligence system | high-risk artificial intelligence system | Narrower | Strong | artificial intelligence | Colorado AI Act; EU AI Act |
| consequential decision | consequential decision | Related | Moderate |  | Employment, housing, credit, insurance, health care, education, legal services |
| algorithmic discrimination / algorithmic bias | algorithmic discrimination; algorithmic bias | Related | Strong | algorithmic |  |
| algorithmic decision-making | algorithmic decision-making | Broader | Strong | algorithmic | AAA's own example of a variant term |
| algorithmic system / algorithmic tool / covered algorithm | algorithmic system; algorithmic tool; covered algorithm | Broader | Moderate | algorithmic |  |
| algorithm | algorithm | Broader | Context |  | Also used for medical dosing, pricing tables and search ranking |
| profiling / automated profiling | profiling; automated profiling | Related | Moderate |  | Privacy bills |
| scoring / risk score / risk assessment instrument | scoring; risk score; risk assessment instrument | Related | Context |  | Includes pretrial and actuarial tools that may not be AI |
| decision support tool / clinical decision support | decision support tool; clinical decision support | Broader | Moderate |  | Health bills |
| algorithmic pricing / surveillance pricing / personalized pricing | algorithmic pricing; surveillance pricing; personalized pricing | Related | Moderate | algorithmic | Pricing and consumer bills |
| rent-setting algorithm / algorithmic rent-setting | rent-setting algorithm; algorithmic rent-setting | Related | Moderate | algorithmic | Housing bills |
| recommendation system / recommender algorithm / addictive feed | recommendation system; recommender algorithm; addictive feed | Related | Moderate |  | Social media and youth-safety bills |
| content moderation algorithm | content moderation algorithm | Related | Moderate |  |  |

## 5. Frontier and foundation models

| Term | Variants | Relation | Signal | In scan | Notes |
|---|---|---|---|---|---|
| frontier model / frontier AI model | frontier model; frontier AI model | Narrower | Strong | AI, frontier model | California SB 53; New York RAISE Act |
| frontier developer / large frontier developer | frontier developer; large frontier developer | Related | Strong |  | California SB 53 |
| large developer | large developer | Related | Moderate |  | New York RAISE Act; generic phrase elsewhere |
| foundation model | foundation model | Narrower | Strong | foundation model |  |
| dual-use foundation model | dual-use foundation model | Narrower | Strong | foundation model | Federal executive-order term |
| general-purpose AI model / general-purpose AI system | general-purpose AI model; general-purpose AI system | Narrower | Strong | AI | EU AI Act |
| covered model | covered model | Narrower | Moderate |  | California SB 1047 (vetoed); generic phrase elsewhere |
| compute threshold / 10^26 operations / floating-point operations (FLOPs) | compute threshold; 10^26 operations; floating-point operations | Related | Strong |  | Size tests for frontier models |
| catastrophic risk / critical harm / systemic risk | catastrophic risk; critical harm; systemic risk | Related | Moderate |  | Strong beside a model term |
| critical safety incident / safety and security protocol | critical safety incident; safety and security protocol | Related | Moderate |  |  |
| red-teaming / adversarial testing / model evaluation | red-teaming; adversarial testing; model evaluation | Related | Moderate |  |  |
| kill switch / full shutdown capability | kill switch; full shutdown capability | Related | Moderate |  |  |

## 6. Chatbots, companions and agents

| Term | Variants | Relation | Signal | In scan | Notes |
|---|---|---|---|---|---|
| chatbot / AI chatbot | chatbot; AI chatbot | Narrower | Strong | AI, chatbot |  |
| companion chatbot / AI companion / companion AI | companion chatbot; AI companion; companion AI | Narrower | Strong | AI, chatbot | California SB 243; youth-safety bills |
| conversational AI / conversational agent | conversational AI; conversational agent | Narrower | Strong | AI |  |
| mental health chatbot / AI therapy / AI therapist | mental health chatbot; AI therapy; AI therapist | Narrower | Strong | AI, chatbot | Health and licensing bills |
| virtual assistant / digital assistant | virtual assistant; digital assistant | Narrower | Moderate |  | Includes older scripted assistants |
| bot / automated online account / social bot | bot; automated online account; social bot | Broader | Moderate |  | Bot-disclosure laws; "bot" needs whole-word matching |
| AI agent / agentic AI / autonomous agent | AI agent; agentic AI; autonomous agent | Narrower | Strong | AI |  |
| intelligent agent / software agent / electronic agent | intelligent agent; software agent; electronic agent | Broader | Moderate |  | "Electronic agent" is an older contract-law term (UETA) |
| human-like / anthropomorphic / emotional dependency | human-like; anthropomorphic; emotional dependency | Related | Context |  | Companion-chatbot bills |
| disclosure that the user is interacting with AI | disclosure that the user is interacting with AI | Related | Strong | AI | Common obligation: "clear and conspicuous notice" |

## 7. Biometrics, surveillance, autonomous systems and sector terms

| Term | Variants | Relation | Signal | In scan | Notes |
|---|---|---|---|---|---|
| facial recognition technology / face recognition / facial surveillance | facial recognition technology; face recognition; facial surveillance | Narrower | Strong |  |  |
| biometric identification / remote biometric identification | biometric identification; remote biometric identification | Related | Moderate |  |  |
| emotion recognition / affect recognition | emotion recognition; affect recognition | Narrower | Strong |  |  |
| gait, voice or iris recognition | gait recognition; voice recognition; iris recognition | Narrower | Moderate |  |  |
| predictive policing | predictive policing | Narrower | Strong |  |  |
| automated license plate reader / ALPR | automated license plate reader; ALPR | Related | Context |  | Usually not AI by definition |
| autonomous vehicle / automated driving system / self-driving | autonomous vehicle; automated driving system; self-driving | Narrower | Moderate |  | Transportation bills; usually tracked separately |
| autonomous weapon system / lethal autonomous weapon | autonomous weapon system; lethal autonomous weapon | Narrower | Strong |  |  |
| unmanned aircraft with autonomous capability / autonomous drone | unmanned aircraft with autonomous capability; autonomous drone | Narrower | Moderate |  | "Unmanned" alone is not AI |
| robot / robotics / humanoid robot | robot; robotics; humanoid robot | Related | Context |  |  |
| AI in hiring / AI-assisted interview / video interview analysis | AI in hiring; AI-assisted interview; video interview analysis | Narrower | Strong | AI | Employment bills |
| AI in prior authorization / utilization review algorithm | AI in prior authorization; utilization review algorithm | Narrower | Strong | AI | Insurance and health bills |
| AI in underwriting / algorithmic underwriting | AI in underwriting; algorithmic underwriting | Narrower | Strong | AI, algorithmic | Insurance bills |
| AI in the practice of law / AI-generated filings / AI-assisted arbitration | AI in the practice of law; AI-generated filings; AI-assisted arbitration | Narrower | Strong | AI | Courts and arbitration bills (H-cluster topics) |
| AI in education / AI tutor / AI-generated coursework | AI in education; AI tutor; AI-generated coursework | Narrower | Strong | AI |  |
| AI in health care / AI-generated patient communication | AI in health care; AI-generated patient communication | Narrower | Strong | AI |  |
| neural data / neurotechnology | neural data; neurotechnology | Related | Watch |  | Brain-data privacy; not AI by itself |

## 8. Governance and obligation terms

| Term | Variants | Relation | Signal | In scan | Notes |
|---|---|---|---|---|---|
| developer / deployer / distributor / provider / integrator | developer; deployer; distributor; provider; integrator | Related | Context |  | Who carries the obligation |
| impact assessment / algorithmic impact assessment / risk assessment | impact assessment; algorithmic impact assessment; risk assessment | Related | Context | algorithmic | Assessment duty (AAA code A04 area; confirm the definition) |
| risk management policy / risk management program / AI governance program | risk management policy; risk management program; AI governance program | Related | Context | AI | Governance duty |
| bias audit / independent audit / third-party audit | bias audit; independent audit; third-party audit | Related | Context |  | Audit duty |
| notice / disclosure / clear and conspicuous / labeling | notice; disclosure; clear and conspicuous; labeling | Related | Context |  | Transparency duty |
| human review / human oversight / human in the loop / meaningful human review | human review; human oversight; human in the loop; meaningful human review | Related | Context |  | Oversight duty (watchlist theme W01) |
| opt out / right to appeal / right to correct / adverse action notice | opt out; right to appeal; right to correct; adverse action notice | Related | Context |  | Individual rights |
| explainability / explanation / reasons for the decision | explainability; explanation; reasons for the decision | Related | Context |  | Explanation duty |
| AI inventory / use-case inventory | AI inventory; use-case inventory | Related | Context | AI | Government-use bills |
| chief AI officer / AI task force / AI commission / advisory council / working group | chief AI officer; AI task force; AI commission; advisory council; working group | Related | Context | AI | Study and governance bodies |
| regulatory sandbox / pilot program / innovation office | regulatory sandbox; pilot program; innovation office | Related | Context |  | Experimentation provisions |
| AI literacy / workforce training on AI | AI literacy; workforce training on AI | Related | Context | AI | Education and workforce provisions |
| procurement of AI / acquisition of AI systems | procurement of AI; acquisition of AI systems | Related | Context | AI | Government purchasing |
| preemption / moratorium on state AI laws | preemption; moratorium on state AI laws | Related | Context | AI | Federal–state relations (AAA code A01) |
| attorney general enforcement / civil penalty / private right of action | attorney general enforcement; civil penalty; private right of action | Related | Context |  | Enforcement (AAA code A14 metadata) |

## 9. False positives and words that need context

| Word or pattern | Usual non-AI meaning | Rule |
|---|---|---|
| AI (inside other words) | "AID", "AIDS", "MAIL", "FAIR" | Whole-word match only, case-sensitive for "AI" |
| AI (abbreviation) | Artificial insemination (agriculture bills), Amnesty International | Require "artificial intelligence" elsewhere in the bill or a definition |
| ML / LLM | Milliliter; Master of Laws | Require "model" or "system" beside it |
| algorithm | Medical dosing, tax formulas, search ranking | Context only |
| automated / automatic | Traffic cameras, automatic renewal, automated phone systems | Context only |
| model | Model legislation, model code, model year | Never alone |
| agent | Insurance agent, real estate agent, registered agent | Require "AI", "software" or "autonomous" beside it |
| inference | Legal inference, adverse inference | Require a model term nearby |
| training | Employee or officer training | Require "data" or "model" beside it |
| learning | Education, "learning disability" | Never alone |
| synthetic | Synthetic drugs, synthetic cannabinoids, synthetic turf | Require "media", "content", "image", "voice" or "video" beside it |
| bot | Part of other words ("bottle", "botanical") | Whole-word match only |
| smart / intelligent | Smart meters, intelligent transportation systems | Context only |
| neural | Neural data, neural tube | Require "network" beside it |
| deep | Many uses | Only "deep learning" and "deepfake" count |
| transformer | Electrical equipment | Require "model" beside it |
| recognition | Union recognition, recognition awards | Require "facial", "voice" or "image" beside it |

## 10. Arbitration impact terms

| Term | Group | Impact | Why it matters | AAA code area |
|---|---|---|---|---|
| may not be waived / non-waivable / void as against public policy | Limits on arbitration | High | A contract, including an arbitration clause, may not be able to waive the right | A01 (Federal Arbitration Act preemption question) |
| pre-dispute arbitration agreement / mandatory arbitration | Limits on arbitration | High | Some bills restrict or bar these for covered claims | A01 |
| private right of action | Limits on arbitration | High | Creates individual claims; whether they can be arbitrated becomes the first question | A14 |
| class action / representative action / public injunctive relief | Limits on arbitration | High | Interacts with class waivers in arbitration agreements | A01 |
| exclusive jurisdiction / in a court of competent jurisdiction | Limits on arbitration | High | May route claims to court | A01 |
| enforced by the attorney general / civil penalty | Limits on arbitration | Medium | Public enforcement runs alongside, not through, private arbitration | A14 |
| delegate / delegation of decision-making | AI used by the arbitrator | High | Defines what an arbitrator may hand to AI; a breach may support vacating an award | H05, C04 |
| decision-making authority / independent judgment / human decision-maker | AI used by the arbitrator | High | Sets the line between preparing a case and deciding it | H05 |
| draft award / AI-assisted drafting | AI used by the arbitrator | High | The California SB 574 boundary | H05 |
| disclosure of the use of generative AI / certify AI use | AI used by the arbitrator | Medium | A disclosure failure can become a challenge to the award | H05, H06 |
| confidential information entered into an AI tool | AI used by the arbitrator | Medium | Arbitration confidentiality versus third-party AI services | E04 |
| verify citations / accuracy of AI-generated filings | AI used by the arbitrator | Medium | Unsupported authority in submissions or awards | H06 |
| meaningful human review / human oversight | Open-ended standards | Medium | Meaningful versus nominal review is contested | W01 |
| substantial factor / material factor / principal basis | Open-ended standards | Medium | Decides whether AI "made" the decision | A04 area |
| reasonable care / reasonably foreseeable / known risks | Open-ended standards | Medium | No fixed test; turns on expert evidence |  |
| materially deceptive / likely to deceive / reasonable person | Open-ended standards | Medium | Fact-heavy; readings diverge |  |
| technically feasible / commercially reasonable / to the extent possible | Open-ended standards | Medium | Turns a duty into a negotiable standard |  |
| AI-generated evidence / authenticity of evidence | Evidence and proof | Medium | Authenticating exhibits that may be synthetic | H06 |
| deepfake / synthetic (as evidence) | Evidence and proof | Medium | Claims that real evidence is fake, and the reverse | H06 |
| provenance / audit log / record retention | Evidence and proof | Medium | Whether the record of what the AI did exists | H06 |
| trade secret / proprietary model | Evidence and proof | Medium | Can block discovery of how the model works | E04 |
| explanation of the decision / reasons for an adverse decision | Evidence and proof | Medium | Sets what must be shown about an AI outcome |  |
| developer / deployer / distributor | Who is liable | Medium | Responsible parties may not share one arbitration agreement |  |
| substantial modification / intentional and substantial modification | Who is liable | Medium | Can shift a developer's duties to a deployer |  |
| affirmative defense / rebuttable presumption / safe harbor | Who is liable | Medium | Shifts the burden of proof (Colorado AI Act wording) |  |
| indemnify / indemnification | Who is liable | Medium | Brings non-signatories and third-party claims into play |  |
| effective date / delayed implementation / moratorium | Timing and conflicting law | Medium | Which law applied, and when | A01 |
| preempt / preemption / savings clause | Timing and conflicting law | High | Federal–state conflict can decide the forum and the rule | A01 |
| different state definitions of the same term | Timing and conflicting law | Medium | Choice-of-law disputes before the merits |  |

## 11. How the terms relate

|  |
|

