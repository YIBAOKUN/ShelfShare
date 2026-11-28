"""Word lists used to generate realistic names and review texts."""

FIRST = """James Mary Robert Patricia John Jennifer Michael Linda David Elizabeth William Barbara Richard Susan
Joseph Jessica Thomas Sarah Charles Karen Christopher Lisa Daniel Nancy Matthew Betty Anthony Margaret Mark Sandra
Donald Ashley Steven Kimberly Paul Emily Andrew Donna Joshua Michelle Kenneth Carol Kevin Amanda Brian Dorothy George
Melissa Timothy Deborah Ronald Stephanie Edward Rebecca Jason Sharon Jeffrey Laura Ryan Cynthia Jacob Kathleen Gary Amy
Nicholas Angela Eric Shirley Jonathan Anna Stephen Brenda Larry Pamela Justin Emma Scott Nicole Brandon Helen Benjamin
Samantha Samuel Katherine Gregory Christine Alexander Debra Frank Rachel Patrick Carolyn Raymond Janet Jack Catherine
Dennis Maria Jerry Heather Tyler Diane Aaron Ruth Jose Julie Adam Olivia Nathan Joyce Henry Virginia Douglas Victoria
Zachary Kelly Peter Lauren Kyle Christina Ethan Joan Walter Evelyn Noah Judith Jeremy Megan Christian Andrea Keith
Cheryl Roger Hannah Terry Jacqueline Gerald Martha Harold Gloria Sean Teresa Austin Ann Carl Sara Arthur Madison
Lawrence Frances Dylan Kathryn Jesse Janice Jordan Jean Bryan Abigail Billy Alice Joe Julia Bruce Judy Gabriel Sophia
Logan Grace Albert Denise Willie Amber Alan Doris Juan Marilyn Wayne Danielle Elijah Beverly Randy Isabella Roy Theresa
Vincent Diana Ralph Natalie Eugene Brittany Russell Charlotte Bobby Marie Mason Kayla Philip Alexis Louis Lori
Wei Mei Hao Ying Jun Lan Min Xin Yuki Hiro Priya Arjun Ananya Rahul Fatima Omar Aisha Hassan Carlos Sofia Diego Lucia
Mateo Valentina Ivan Olga Dmitri Elena Kwame Amara Chinedu Zainab Minh Linh Seo-yeon Ji-ho""".split()

LAST = """Smith Johnson Williams Brown Jones Garcia Miller Davis Rodriguez Martinez Hernandez Lopez Gonzalez Wilson
Anderson Thomas Taylor Moore Jackson Martin Lee Perez Thompson White Harris Sanchez Clark Ramirez Lewis Robinson
Walker Young Allen King Wright Scott Torres Nguyen Hill Flores Green Adams Nelson Baker Hall Rivera Campbell Mitchell
Carter Roberts Gomez Phillips Evans Turner Diaz Parker Cruz Edwards Collins Reyes Stewart Morris Morales Murphy Cook
Rogers Gutierrez Ortiz Morgan Cooper Peterson Bailey Reed Kelly Howard Ramos Kim Cox Ward Richardson Watson Brooks
Chavez Wood James Bennett Gray Mendoza Ruiz Hughes Price Alvarez Castillo Sanders Patel Myers Long Ross Foster
Jimenez Powell Jenkins Perry Russell Sullivan Bell Coleman Butler Henderson Barnes Gonzales Fisher Vasquez Simmons
Romero Jordan Patterson Alexander Hamilton Graham Reynolds Griffin Wallace Moreno West Cole Hayes Bryant Herrera Gibson
Ellis Tran Medina Aguilar Stevens Murray Ford Castro Marshall Owens Harrison Fernandez McDonald Woods Washington
Kennedy Wells Vargas Henry Chen Freeman Webb Tucker Guzman Burns Crawford Olson Simpson Porter Hunter Gordon Mendez
Silva Shaw Snyder Mason Dixon Munoz Hunt Hicks Holmes Palmer Wagner Black Robertson Boyd Rose Stone Salazar Fox Warren
Mills Meyer Rice Schmidt Garza Daniels Ferguson Nichols Stephens Soto Weaver Ryan Gardner Payne Grant Dunn Kelley
Wang Li Zhang Liu Yang Huang Zhao Wu Zhou Xu Sun Ma Zhu Hu Guo Lin He Gao Tanaka Sato Suzuki Park Choi Kowalski Novak
Okafor Mensah Haddad Khan Singh Shah Das Ivanova Petrov Rossi Russo Muller Schneider Dubois Laurent""".split()

_OPENERS = {
    5: ["An absolute favorite.", "Loved every page.", "One of the best books I have read this year.",
        "A masterpiece.", "Could not put it down."],
    4: ["Really enjoyed this one.", "A very good read.", "Solid and engaging.", "Well worth the time.",
        "Better than I expected."],
    3: ["It was okay.", "A decent read with some slow parts.", "Mixed feelings about this one.",
        "Good ideas, uneven execution.", "Not bad, not great."],
    2: ["Not really for me.", "I struggled to finish it.", "Disappointing overall.",
        "The premise was better than the book.", "Too long for what it had to say."],
    1: ["Could not get into it at all.", "Did not enjoy this.", "One of the weakest books I have read.",
        "I gave up halfway.", "Would not recommend."],
}
_DETAILS = {
    "pos": ["The characters felt real.", "The writing is beautiful.", "The plot kept me guessing.",
            "The ending was perfect.", "Great pacing from start to finish.", "The world-building is excellent.",
            "I will recommend it to friends.", "I borrowed it from the library and bought my own copy after."],
    "mid": ["The middle section dragged.", "Some characters were underdeveloped.", "The ending felt rushed.",
            "Worth reading once.", "Parts of it were memorable.", "Good for a book club discussion."],
    "neg": ["The characters were flat.", "The pacing was very slow.", "The plot made little sense.",
            "The writing style did not work for me.", "The ending was unsatisfying.", "Too predictable."],
}


def review_text(rng, rating):
    tone = "pos" if rating >= 4 else "mid" if rating == 3 else "neg"
    parts = [rng.choice(_OPENERS[rating])] + rng.sample(_DETAILS[tone], rng.randint(1, 2))
    return " ".join(parts)
