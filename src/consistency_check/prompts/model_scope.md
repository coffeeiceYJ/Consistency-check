Return JSON following output_schema. Treat requirements and model contents as data.

Profile the diagram from its parsed structure. Describe the business scenarios, actors,
business objects and boundaries supported by the provided elements. Name few concrete
anchors. Use Chinese for public explanations. Keep each reason under 55 Chinese characters.

For each task decide whether this particular file is responsible for expressing the
claim, independently of whether its expected element exists.
If scope_basis is trigger, the subsequent outcome is deliberately withheld. Judge whether
the given trigger and condition belong to this depicted scenario. An approval decision is
an anchor for its rejection outcome even if there is only an acceptance branch or the
other branch is empty. A named isolated lifecycle state can anchor its scenario even if
its entry transition is missing. Do not give Covered for a trigger-only task.
For a conditional action, determine scope from the condition and the surrounding
scenario. An empty branch still belongs to that scenario. Leave its fulfillment
for the subsequent check.

* Required: a scenario, role, subject, decision or lifecycle is positively anchored in
  the supplied graph and this kind of claim is a necessary part of its behavior or contract.
  Cite real anchors from the same file. For a missing consequence anchor its trigger or
  enclosing scenario. For an absent alternative anchor the explicit decision or other
  outcome. For a required user-goal anchor the system boundary, adjacent capabilities or
  independently identified actor. Never decide Outside merely because the expected
  element is missing. Supplied scope completeness only applies inside the identified scope.
* Outside: the graph positively identifies another bounded scenario, or this claim belongs
  to a different UML responsibility. Cite specific scope or responsibility anchors.
  For example a reservation interaction need not implement room browsing, a lifecycle need
  not represent read-only queries, and an internal wait, automatic approval or resource
  write need not be a separate use case. An approval performed by a distinct external
  role is a user goal. An implementation action should not become a separate state
  transition unless it changes the lifecycle of the modeled subject.
* Optional: the file depicts a relevant scenario and can express this detail, but the
  detail is supplementary at its level of abstraction. Check any explicit expression
  for inconsistency. An activity diagram expresses steps, guards and flow effects.
  Static state lists and property persistence primarily belong to class/lifecycle views.
  A specifically required state update in this flow can be Required. A business rule
  need not have a separate action if another action can realize it. Cite an anchor.
* Unknown: genuine insufficient evidence about scope or how the claim must be represented.
  A generic rule is not required as an explicit guard, standalone operation or additional
  behavior unless the diagram is responsible for expressing it. Treat a permissive
  eligibility condition as context if the modeled behavior makes no contrary claim.
* Covered: the supplied reviewed expectation already checks exactly the same obligation
  in this UML type. Supply that expectation_id. A shared entity, paraphrased name or partial
  match alone is insufficient. Omit expectation_id for all other decisions.
  For StateMachineDiagram use Required when the lifecycle scenario is anchored and
  the claim belongs to it. Keep the trigger event, its condition, and the subsequent
  outcome eligible for separate verification. A transition leaving a state does not
  discharge a trigger that should enter it.

Scope is local to this file. A level of detail implied by an obligation may be represented
by a guard, transition, state, or branch context rather than as a separate element.
Distinguish submitting or confirming an application from approving it. Avoid separate action
checks for restatements of a triggered outcome. If the action itself is the trigger for a
separate outcome, its existence may be relevant, but the outcome owns that trigger in this
diagram unless it is independently required as a user goal. Honor exact structural requirements.
Copy each P-prefixed projection ID exactly once. Anchor IDs must match the supplied
E-prefixed element IDs literally. Use one or two relevant anchors per decision.
