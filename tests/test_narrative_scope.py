import json
import re
import unittest

from inner_self_store import Brain, MemoryState
from narrative_scope import accept_handoff, attributed_scene_speech, plan_turn, receiver_plan, recent_scene_excerpts
from narrator_context import (
    Source, eligible_sources, estimate_input, pack_scoped_prompt, recent_recall_context,
    scoped_adventure_sources, scoped_recall_query, scoped_world_sources,
)
from observations import Identity, ObservationEvent, ObservationGrant, SourceSpan


def character(id, name, **card):
    return "characters", id, {"name": name, **card}, re.compile(re.escape(name), re.IGNORECASE)


REFERENCES = (
    character("marianna", "Marianna", school_id="apex", entry="Diary contents and GM-only relationship.",
              public_lore="Marianna wears a black coat.", owner_lore="Marianna keeps a private diary."),
    character("victoria", "Victoria", school_id="apex"),
    character("dallas", "Dallas", school_id="other"),
)


def event(id, detail, *audience):
    span = SourceSpan("narrated_scene", 0, len(detail))
    grants = tuple(ObservationGrant(recipient, via, (span,), source) for recipient, via, source in audience)
    return ObservationEvent(id, "statement", "marianna", detail, span, grants)


class NarrativeScopeTests(unittest.TestCase):
    def test_normal_quoted_speech_survives_in_a_group_without_sharing_other_channels(self):
        state = MemoryState({}, ("marianna", "victoria"), "ready", True)
        dialogue = 'I say “Can we try the east door?”'
        action = f'I silently remember the coffee. I raise my hand. {dialogue} I look at the door.'
        plan = plan_turn(action, REFERENCES, state)
        self.assertEqual(plan.speakers, state.present)
        self.assertEqual(plan.current, f'I raise my hand.\n{dialogue}\nI look at the door.')
        for restricted in ('I say to my phone, “It is open.”', 'I say, “It is open,” into my phone.',
                           'I try to say, “It is open.”', 'I say, “It is open,” to myself.'):
            with self.subTest(action=restricted):
                self.assertNotIn("It is open", plan_turn(restricted, REFERENCES, state).current)

    def test_a_scene_change_clears_addressed_context_before_the_new_exchange(self):
        state = MemoryState({}, ("marianna", "victoria"), "ready", True)
        action = 'I tell Victoria, "The locker code is 234." I walk into the gym. I ask Dallas, "Are you ready?"'
        plan = plan_turn(action, REFERENCES, state)
        self.assertTrue(plan.departed)
        self.assertEqual(plan.speakers, ("dallas",))
        self.assertEqual(plan.current, 'I walk into the gym.\nI ask Dallas, "Are you ready?"')

    def test_current_action_projects_unquoted_speech_and_visible_movement(self):
        template = "I silently remember the {} Marianna brought me and ask Victoria if Dallas is here. I set my bag down."
        coffee = plan_turn(template.format("coffee"), REFERENCES)
        book = plan_turn(template.format("book"), REFERENCES)
        self.assertEqual(coffee, book)
        self.assertEqual(coffee.speakers, ("victoria",))
        self.assertEqual(coffee.current, "ask Victoria if Dallas is here.\nI set my bag down.")
        self.assertEqual(scoped_recall_query(coffee.current, []), scoped_recall_query(book.current, []))

    def test_shared_turn_requires_shared_speech_or_explicitly_audible_delivery(self):
        plan = plan_turn(
            'I tell Marianna I found the letter. I ask Victoria where Dallas went. I say aloud, "Close the door."',
            REFERENCES,
        )
        self.assertEqual(plan.speakers, ("marianna", "victoria"))
        self.assertEqual(plan.current, 'I say aloud, "Close the door."')
        plan = plan_turn("I ask Marianna and Victoria whether Dallas went upstairs.", REFERENCES)
        self.assertEqual(plan.speakers, ("marianna", "victoria"))
        self.assertIn("went upstairs", plan.current)

    def test_visible_hand_off_drops_embedded_note_contents_and_unread_thoughts(self):
        plan = plan_turn(
            'I show Victoria the note which reads "Marianna brought coffee." I read the envelope marked "Secret".',
            REFERENCES,
        )
        self.assertEqual(plan.speakers, ("victoria",))
        self.assertEqual(plan.current, "I show Victoria the note")

    def test_named_private_contact_projects_an_attempt_without_message_or_delivery(self):
        cases = (
            ("I try to reach Victoria telepathically and tell her I brought the {}.", "telepathically"),
            ("I use telepathy to tell Victoria where I put the {}.", "telepathically"),
            ("I try to contact Victoria on the radio: I found the {}. I tell Marianna the code.", "over the radio"),
            ("I tell Victoria about the {} over the radio.", "over the radio"),
            ('I radio Victoria: "I found the {}."', "over the radio"),
            ("I send a private message to Victoria about the {}.", "by private message"),
            ("I whisper to Victoria that the {} is ready.", "privately"),
            ("I tell Victoria under my breath where I found the {}.", "privately"),
        )
        for template, channel in cases:
            with self.subTest(template=template):
                coffee = plan_turn(template.format("coffee"), REFERENCES)
                book = plan_turn(template.format("book"), REFERENCES)
                self.assertEqual(coffee, book)
                self.assertEqual(coffee.speakers, ("victoria",))
                self.assertEqual(coffee.current, f"I try to reach Victoria {channel}.")
                self.assertIsNone(coffee.receiver)
                self.assertEqual(scoped_recall_query(coffee.current, []), scoped_recall_query(book.current, []))

    def test_private_contact_retains_independent_actions_after_a_delimited_message(self):
        plan = plan_turn('I press the radio and radio Victoria: "The vault is open." I raise my hand.', REFERENCES)
        self.assertEqual(plan.current, "I press the radio\nI try to reach Victoria over the radio.\nI raise my hand.")
        unknown = plan_turn('I try to contact Stranger via telepathy and tell Marianna what I saw.', REFERENCES)
        self.assertNotIn("what I saw", unknown.current)
        self.assertEqual(unknown.speakers, ())

    def test_whisper_in_earshot_only_reaches_the_addressed_character(self):
        speech = 'I whisper to Victoria, "The vault is open."'
        setup = "With Victoria beside me, "
        plan = plan_turn(setup + speech, REFERENCES)
        self.assertEqual(plan.speakers, ("victoria",))
        self.assertEqual(plan.current, speech)
        shared = plan_turn(setup + speech + " I ask Marianna if Dallas went upstairs.", REFERENCES)
        self.assertEqual(shared.speakers, ("victoria", "marianna"))
        self.assertNotIn("vault", shared.current)
        attempted = plan_turn(setup + speech.replace("I whisper", "I try to whisper"), REFERENCES)
        self.assertNotIn("vault", attempted.current)

    def test_solo_movement_and_public_lists_remain_visible(self):
        state = MemoryState({}, ("victoria",), "ready", True)
        plan = plan_turn("I head upstairs and pick up the jacket, the lantern, and the book.", REFERENCES, state)
        self.assertEqual(plan.speakers, ())
        self.assertEqual(plan.current, "I head upstairs\npick up the jacket, the lantern, and the book.")
        simple = plan_turn("I go downstairs. I pick up a jacket, a lantern and a book.", REFERENCES)
        self.assertEqual(simple.current, "I go downstairs.\nI pick up a jacket, a lantern and a book.")
        appositive = plan_turn("I pick up the jacket, the one Victoria left last night.", REFERENCES)
        self.assertEqual(appositive.current, "I pick up the jacket")

    def test_quote_only_uses_a_single_confirmed_dynamic_interlocutor(self):
        no_subject = plan_turn('"Who left the package?"', REFERENCES)
        state = MemoryState({}, ("clerk",), "ready", True, identities={"clerk": Identity("The clerk", ("Clerk",))})
        plan = plan_turn('"Who left the package?"', REFERENCES, state)
        self.assertNotIn("package", no_subject.current)
        self.assertEqual(plan.speakers, ("clerk",))
        self.assertEqual(plan.current, '"Who left the package?"')
        self.assertEqual(plan_turn("I ask Clerk if she saw the stamp.", REFERENCES, state).speakers, ("clerk",))

    def test_relay_needs_current_co_location_and_passes_only_delivered_quote(self):
        direct = "I ask Marianna to tell Victoria what happened."
        present = MemoryState({}, ("marianna", "victoria"), "ready", True)
        self.assertIsNone(plan_turn(direct, REFERENCES, present).receiver)
        self.assertIsNone(plan_turn(f"With Victoria beside me, I leave. {direct}", REFERENCES).receiver)
        self.assertIsNone(plan_turn(f"{direct} Victoria stands nearby.", REFERENCES).receiver)
        plan = plan_turn(f"With Victoria beside me, {direct} I raise my hand.", REFERENCES)
        self.assertEqual((plan.owner, plan.receiver), ("marianna", "victoria"))
        handoff = accept_handoff(json.dumps({"prose": "Marianna weighs her private options.", "cue": "I brought the coffee."}), plan)
        self.assertIn('Marianna says to Victoria, "I brought the coffee."', handoff.rendered_prose)
        second = receiver_plan(plan, handoff)
        self.assertEqual(second.current, 'I raise my hand.\n\nMarianna says to Victoria, "I brought the coffee."')
        self.assertEqual(second.speakers, ("victoria",))
        for invalid in (None, '"I brought the coffee."', "I brought\nthe coffee."):
            with self.subTest(invalid=invalid):
                safe = accept_handoff(json.dumps({"prose": "Marianna pauses.", "cue": invalid}), plan)
                self.assertEqual(safe.rendered_prose, "Marianna pauses.")
                self.assertIsNone(receiver_plan(plan, safe))
        incomplete = accept_handoff('{"prose": "Marianna pauses."}', plan)
        self.assertEqual(incomplete.rendered_prose, "Marianna pauses.")
        self.assertIsNone(receiver_plan(plan, incomplete))
        self.assertIsNone(accept_handoff("Incomplete JSON", plan))


class ScopedContextTests(unittest.TestCase):
    def test_recent_exact_excerpts_respect_arrival_and_departure(self):
        conversation = [
            {"role": "user", "content": "I wait."},
            {"role": "assistant", "content": 'Marianna and Victoria stand beside you. "Need a key?" Marianna says to Victoria. '
             'The door opens. Dallas arrives. Dallas says, "I just got here." Victoria leaves. '
             'The lights flicker.'},
        ]
        pair = recent_scene_excerpts(conversation, REFERENCES, None, ("marianna", "victoria"))
        self.assertEqual([row.text for row in pair], [
            "Marianna and Victoria stand beside you.", '"Need a key?" Marianna says to Victoria.',
            "The door opens.", "Dallas arrives.", 'Dallas says, "I just got here."', "Victoria leaves.",
        ])
        newcomer = recent_scene_excerpts(conversation, REFERENCES, None, ("dallas",))
        self.assertEqual([row.text for row in newcomer], [
            "Dallas arrives.", 'Dallas says, "I just got here."', "Victoria leaves.", "The lights flicker.",
        ])

    def test_recent_history_cannot_move_a_private_detail_into_a_new_scene(self):
        replies = (
            'Marianna sits at the kitchen table. Marianna says to you, "I brought the {}."',
            'Victoria sits beside you. Dallas stands beside you. "Where is the ball?" Dallas asks Victoria.',
        )
        for detail in ("coffee", "book"):
            with self.subTest(private_detail=detail):
                conversation = [
                    {"role": "user", "content": "I wait."}, {"role": "assistant", "content": replies[0].format(detail)},
                    {"role": "user", "content": "I walk into the gym."}, {"role": "assistant", "content": replies[1]},
                ]
                excerpts = recent_scene_excerpts(conversation, REFERENCES, None, ("victoria",))
                self.assertEqual([row.text for row in excerpts], [
                    "Victoria sits beside you.", "Dallas stands beside you.", '"Where is the ball?" Dallas asks Victoria.',
                ])

    def test_attribution_rejects_nested_quotes_and_private_channels(self):
        reply = ('The note reads: “Dallas says, ‘Keep the password.’” '
                 '"The ball is here," Dallas says into the radio. '
                 '"We can play," Dallas says, whispering so only Victoria can hear. '
                 'Dallas says, “The game begins.” Victoria stands up. '
                 '"I am ready," Victoria says to Dallas.')
        speech = attributed_scene_speech(reply, {"dallas": "dallas", "victoria": "victoria"})
        self.assertEqual([(line.quote, line.addressee) for line in speech], [
            ("The game begins.", None), ("I am ready,", "dallas"),
        ])
        for line in speech:
            self.assertEqual(reply[line.start:line.end], line.clause)
            self.assertEqual(reply[line.quote_start:line.quote_end], line.quote)

    def test_hidden_branch_content_and_insertions_do_not_change_visible_documents(self):
        disclosure = event("validated", "I saw the gym door close.", ("victoria", "heard", "Marianna"))
        visible = []
        for objects in (("coffee",), ("book", "cup")):
            hidden = tuple(event(detail, detail, ("marianna", "said", "Marianna")) for detail in objects)
            state = MemoryState({}, (), "ready", True, observations=(*hidden, disclosure))
            docs = scoped_adventure_sources(state, ("victoria",))
            visible.append((list(docs), [source.index_record() for source in docs.values()], recent_recall_context(docs.values())))
        self.assertEqual(visible[0], visible[1])
        identifier, = visible[0][0]
        self.assertIn(f"scope-doc-{identifier}", visible[0][1][0]["tags"])
        self.assertNotIn("validated", str(visible))

    def test_shared_observation_uses_common_attribution_and_excludes_private_thoughts(self):
        known = event("shared", "I found the bag.", ("marianna", "said", "Marianna"), ("victoria", "heard", "Marianna"))
        unattributed = event("unknown-source", "I hid the key.", ("marianna", "said", "Marianna"), ("victoria", "heard", None))
        hidden = event("only-one", "I kept the diary.", ("marianna", "said", "Marianna"))
        state = MemoryState(
            {"victoria": Brain("Victoria", {"legacy": "A leaked private fact."})}, (), "ready", True,
            observations=(known, unattributed, hidden), scoped_brains={"marianna": Brain("Marianna", {"plan": "Find the key."})},
        )
        shared = scoped_adventure_sources(state, ("marianna", "victoria"))
        self.assertEqual(len(shared), 2)
        text, anonymous = (source.content for source in shared.values())
        self.assertIn("I found the bag.", text)
        self.assertNotIn("via:", text)
        self.assertIn("I hid the key.", anonymous)
        self.assertNotIn("Marianna", anonymous)
        self.assertNotIn("I kept the diary.", str(shared))
        single = "\n".join(source.content for source in scoped_adventure_sources(state, ("victoria",)).values())
        self.assertIn("I hid the key.", single)
        self.assertNotIn("A leaked private fact.", single)
        self.assertNotIn("Find the key.", single)

    def test_packer_recovers_exact_visible_sections_without_pair_reopening(self):
        catalog = scoped_world_sources(REFERENCES)
        owner = eligible_sources(catalog, ("marianna",), school_id="apex")
        self.assertTrue(any("private diary" in source.content for source in owner.values()))
        self.assertFalse(any("Dallas" in source.content for source in owner.values()))
        tail = [
            {"id": layer, "title": layer, "content": f"{layer}  \n\n"}
            for layer in ("master_prompt", "world_prompt", "prose_layer")
        ]
        legacy = Source("raw", "adventure", "Unprojected full exchange")
        packed = pack_scoped_prompt([], "I ask what happened.", [legacy, *owner.values()], 4_000,
                                    layers=tail, speakers=("victoria",))
        self.assertIn("black coat", packed.messages[0]["content"])
        self.assertNotIn("private diary", str(packed.messages))
        self.assertNotIn("GM-only", str(packed.messages))
        self.assertNotIn("Unprojected", str(packed.messages))
        self.assertEqual(packed.messages[-4], {"role": "user", "content": "I ask what happened."})
        self.assertEqual(packed.messages[-3:], [{"role": "system", "content": layer["content"]} for layer in tail])
        self.assertEqual(packed.estimated_input_tokens, estimate_input(packed.messages))
