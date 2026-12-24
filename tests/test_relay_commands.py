"""Synthetic transcripts for the direct, local Relay control grammar."""
from unittest import TestCase

from relay_commands import parse


VOICES = [dict(name=name,id=name.lower(),description="US English") for name in
          ("Heart","Bella","Michael","Adam","David","Zira","Mark")]


class CommandTests(TestCase):
    def check(self, expected, *examples, voices=VOICES):
        for text in examples:
            with self.subTest(text=text):
                self.assertEqual(parse(text,voices),expected)

    def test_picks_an_available_voice_by_name(self):
        for item in VOICES:
            name = item["name"]
            self.check(("voice",item["id"]),
                       f"Hey, Relay, could you please change your voice to {name}?",
                       f"Use {name}’s voice.", f"Switch to {name}", f"Try the {name} voice, please.")
        self.check(("voice","zira"),"Use Microsoft Zira's voice","Set Relay’s voice to Zira",
                   "Switch to Microsoft Zira")
        catalog = [dict(name="Bella",id="af_bella",description="Example")]
        self.check(("voice","af_bella"),"Use Bella’s voice.",voices=catalog)

    def test_natural_and_male_or_female_choices_use_only_the_catalog(self):
        additional=[dict(name=n,id=n.lower()) for n in ("Sarah","Puck","Emma","George")]
        self.check(("voice","sarah"),"Sound less robotic",voices=VOICES+additional)
        self.check(("voice","puck"),"Use a male voice",voices=additional)
        self.check(("voice","emma"),"Use a female voice",voices=additional[2:])
        self.check(("voice","heart"),"Sound less robotic","Can you make your voice sound more natural?",
                   "Talk more naturally","I’d like a more natural voice","Use a female voice",
                   "Speak in a woman’s voice","Can you sound less like a robot?",
                   "Change your voice to be more natural", "Make yourself sound more like a human")
        self.check(("voice","michael"),"Switch to a male voice.", "Use a man's voice.",
                   "Make your voice sound male","Change your voice to sound masculine")
        self.check(("voice","mark"),"Use a male voice",voices=VOICES[-3:])
        self.check(("list",None),"Use a female voice","Change your voice to Alexa",
                   "Make your voice less robotic",voices=[VOICES[-1]])

    def test_voice_options_and_request_for_another_choice(self):
        self.check(("list",None),"What voices do you have?", "Can you list your voices?",
                   "What other voices can I choose from?", "Show me your voice options",
                   "What voice are you using?", "How can I change your voice?",
                   "Do you have any other voices?", "What voice choices are available?",
                   "What are your voice options?", "Can I hear the different voices?")
        self.check(("next",None),"Change your voice", "Can you switch voices?",
                   "Try another voice.", "I want you to use a different voice", "Next voice",
                   "Can you change your voice for me?")
        self.check(("reset",None),"Reset your voice", "Undo the last voice change",
                   "Use the default voice", "Restore your voice settings.")

    def test_speed(self):
        self.check(("speed","slower"),"Talk slower","Can you speak more slowly?",
                   "Slow down your voice","Make your voice a bit slower")
        self.check(("speed","faster"),"Talk a little faster","Read faster",
                   "Speed up your voice", "Increase your speaking rate")
        self.check(("speed","normal"),"Reset your speaking speed","Speak normally again",
                   "Talk at normal speed","Set your speech rate to normal")

    def test_mute_is_distinct_from_end_conversation(self):
        self.check(("spoken",False),"Mute your voice", "Just text", "Mute",
                   "Switch to text-only", "Turn off spoken replies","Turn your voice off")
        self.check(("spoken",True),"Unmute", "Turn your voice back on",
                   "Enable spoken replies", "Answer out loud", "Unmute yourself")
        self.check(None,"Stop","Please stop talking", "Stop listening", "Close this conversation",
                   "Mute the microphone","Turn off the radio", "Turn your microphone on")

    def test_style_only_for_general_preferences(self):
        self.check(("style","short"),"Make your answers shorter", "Give me concise responses",
                   "Please be more concise", "I prefer shorter replies", "Answer briefly")
        self.check(("style","detailed"),"Give me more detailed replies", "Be more detailed",
                   "Make your responses longer from now on", "Respond in more detail")
        self.check(("style","normal"),"Reset your response length","Answer normally again",
                   "Use normal replies")
        self.check(None,"Give me more detail","Give me a short story", "Make your answer shorter",
                   "Make your responses shorter for this one client", "Answer briefly about space")

    def test_self_modification_asks_for_supported_settings_only(self):
        self.check(("help",None),"Modify yourself", "Change something about yourself",
                   "What can you change about yourself?", "Can you edit your own source code?",
                   "Modify your own code to keep my preferences.", "Change your settings",
                   "What settings can I change?", "Change how you talk", "Adjust your voice pitch")

    def test_direct_learning_questions_and_program_suggestions_only(self):
        self.check(("improvement",None),"How can you improve yourself?", "What have you learned?",
                   "Can you self-improve?", "Can you improve yourself?", "How can you improve?",
                   "Are you learning?", "How do you learn from your mistakes?",
                   "What can you do to improve yourself?", "Give me a suggestion on how you can improve.",
                   "Hey Relay, what have you learned from your mistakes?", "Suggest an improvement.",
                   "What can you improve about yourself?", "How could you improve your reasoning?",
                   "How can you improve your own program?", "How can you reason better?",
                   "Could you suggest an improvement to Relay?", "Suggest an improvement to your code.",
                   "Give me a suggestion on how you can improve yourself.")
        self.check(None,"What have you learned about Jupiter?", "Suggest an improvement to my program",
                   "How can I improve my reasoning?", "Tell me how to improve a program",
                   "What have you learned and what should I read?", "What have you learned? Open Firefox",
                   "Suggest an improvement, then change your code", "Don't suggest an improvement",
                   "If possible suggest an improvement", "Say ‘What have you learned?’",
                   "How can you improve yourself and reset my voice?")

    def test_no_instructions_from_examples_conditions_or_other_people(self):
        self.check(None, None, 5, [], "  ", "switch to Bella"+" "*550,
                   "'Talk faster'", "“Use Adam’s voice”", 'Say "Change your voice to Bella."',
                   "How do I make a robot voice?", "Please don't change your voice",
                   "Don't mute your voice", "Never change your voice", "Do not modify yourself",
                   "If you can, use Bella's voice", "Change your voice to Adam if he agrees",
                   "Modify his voice", "Change my voice", "Make the video less robotic",
                   "Change your presentation to include an intro", "Rewrite your last answer",
                   "Open Voice Recorder", "Use a male actor", "Give me a male", "Select the voice file",
                   "Email Mark", "Use Mark to write an article", "Change your voice and open Firefox",
                   "Talk slower, then mute your voice", "What happens if I switch to Adam?")
