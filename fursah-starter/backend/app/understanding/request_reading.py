"""Block: read the user's Arabic request into filters, using the model.

Spec
----
read_request(query, profile, constraints, llm, resolution=None) -> SearchFilters

Input:  the free-text Arabic `query`, the UserProfile and the form's
        SearchConstraints (schemas.py); `llm` is your ModelClient (or anything
        with the same `complete(messages, response_schema) -> dict`).
        `resolution` is DiscoveryRequest.constraint_resolution: after a
        conflict, the user chose "query" or "profile" (the form).
Output: SearchFilters that merge what the query says with what the form says.

Rules:
- Ask the model for a JSON object that matches a schema you write (topic,
  types, cities, modes, dates, budget, duration). Check its answer: a missing
  key, a wrong type or a city outside data/profile-options.json raises
  InvalidModelOutputError (infrastructure/errors.py). Never pass unchecked
  model output on. Name each schema property with plain English words
  (topic, types, cities, modes, budget, duration, date from, date to): the
  fake model in the check finds your properties by those words. A value the
  query does not state is null.
- The form is the user's explicit choice: a form value the query does not
  contradict is kept.
- The query and the form contradict each other (the query says Riyadh, the form
  says Jeddah) -> put the field name in `conflicts` unless `resolution` says
  which side wins. Use the SearchFilters field names (models.py): cities,
  opportunity_types, delivery_modes, max_budget_sar, max_duration_days,
  available_from, available_to. After resolution
  "query" the query's value is used; after "profile" the form's value is.
- The model reads the text; it does not decide eligibility or availability.
- `readable` lists the filters in plain words, for the reply's
  interpreted_filters.

Example:
  query «ورشة بايثون حضورية في جدة»  form: location_preference None
  -> topic "بايثون", opportunity_types ["workshop"], delivery_modes
     ["in_person"], cities ["جدة"], conflicts [].

Check: checks/test_request_reading.py runs against a fake model with canned
answers, so it needs no key.
"""
from __future__ import annotations

from ..models import SearchFilters
from ..schemas import SearchConstraints, UserProfile


def read_request(query: str, profile: UserProfile, constraints: SearchConstraints, llm,
                 resolution: str | None = None) -> SearchFilters:
    raise NotImplementedError("read_request")
