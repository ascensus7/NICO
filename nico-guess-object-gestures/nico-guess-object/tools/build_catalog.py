"""Authored object facts, not invented image attributes. Rebuild objects.json."""
import json
from pathlib import Path

# id, detection description, Slovak name, English name, SK aliases, EN aliases,
# COCO-80 category (where available), six SK facts, six EN facts.
ROWS = [
("mug","cup","hrnček","mug","hrnček,šálka","mug,cup",41,
 "Na stole často sprevádzam krátku prestávku počas dňa.|Obsah si ku mne ľudia prinesú zvonka.|Bývam otvorený hore a mávam bočné uško.|Dá sa zo mňa piť čaj alebo káva.|Pri použití ma zdvihneš smerom k svojim ústam.|Môj obsah môže zmeniť teplotu rúk okolo mňa.",
 "I often accompany a short break during the day.|People bring my contents to me from elsewhere.|I am open at the top and often have a handle.|You can drink tea or coffee from me.|You lift me towards your mouth when using me.|My contents can change the temperature of nearby hands."),
("bottle","bottle","fľaša","bottle","fľaša,fľaška","bottle",39,
 "Na výlet sa hodím, keď potrebujete niečo preniesť.|Môj obsah by sa bez stien ľahko rozlial.|Moje telo býva širšie než moje úzke hrdlo.|Často vo mne nosíte vodu alebo iný nápoj.|Otvor sa zvyčajne dá uzavrieť pomocou vrchnáka.|Keď som prázdna, môžem stále zaberať rovnaké miesto.",
 "I am useful when you take supplies on a trip.|Without my walls my contents would easily spill.|My body is often wider than my narrow neck.|You often carry water or another drink in me.|My opening can usually be closed with a cap.|Even when empty I may occupy the same space."),
("spoon","spoon","lyžica","spoon","lyžica,lyžička","spoon,teaspoon,tablespoon",44,
 "Často ma používate v čase spoločného jedla.|Malé množstvo niečoho prenášam medzi dvoma miestami.|Mám dlhšiu rúčku a zaoblenú plytkú priehlbinu.|Pomáham vám jesť polievku alebo miešať nápoj.|Na rozdiel od niektorých príborov nemám žiadne zuby.|Tekutina vo mne zostane, iba keď ma správne nakloníte.",
 "People often use me when sharing a meal.|I move a small amount between two places.|I have a long handle and a shallow hollow.|I help you eat soup or stir a drink.|Unlike some other cutlery I have no teeth.|Liquid stays with me only when I am tilted correctly."),
("book","book","kniha","book","kniha,knižka","book",73,
 "Môžem vám sprístupniť informácie bez elektrickej energie.|Po otvorení sa postupne presúvate medzi mojimi časťami.|Mám obálku a veľa strán spojených pri okraji.|Pri čítaní obraciate moje papierové strany jednu po druhej.|Vnútri môžete nájsť napísaný príbeh alebo odborný výklad.|Dokážem vás preniesť na miesto bez fyzického cestovania.",
 "I can make information available without electrical power.|After opening me you move through my sections.|I have covers and many pages joined along an edge.|While reading you turn my paper pages one by one.|Inside you may find a written story or an explanation.|I can take you somewhere without physically moving you."),
("pen","pen","pero","pen","pero,guľôčkové pero","pen,ballpoint pen",None,
 "Často ma nájdete v škole alebo pri pracovnom stole.|Pohyb vašej ruky mením na viditeľnú stopu.|Som úzky predmet, ktorý sa drží medzi prstami.|Na papieri dokážem vytvoriť slová pomocou atramentu.|Môj malý hrot sa pri písaní dotýka povrchu.|Dokážem zachytiť myšlienku bez použitia obrazovky alebo klávesnice.",
 "You often find me at school or on a desk.|I turn movements of your hand into visible marks.|I am a narrow object held between the fingers.|I can form written words on paper using ink.|My small tip touches the surface while writing.|I can capture a thought without a screen or typing."),
("phone","cell phone","telefón","phone","telefón,mobil,mobilný telefón","phone,cell phone,mobile phone,smartphone",67,
 "Pomáham ľuďom, ktorí sa nenachádzajú na rovnakom mieste.|Môžem upozorniť na udalosť zvukom alebo krátkou vibráciou.|Často mám plochý displej a zmestím sa do vrecka.|Môžete pomocou mňa niekomu zavolať alebo poslať správu.|Na používanie potrebujem energiu uloženú vo svojej batérii.|Dokážem spojiť vzdialené hlasy bez priameho stretnutia ľudí.",
 "I help people who are not in the same place.|I can announce events with sound or a vibration.|I often have a flat screen and fit in a pocket.|You can use me to call someone or send messages.|I need energy stored in my battery to operate.|I can connect distant voices without people meeting directly."),
("key","key","kľúč","key","kľúč,kľúčik","key,door key",None,
 "Ľudia ma často kontrolujú pred odchodom zo svojho domu.|Môj tvar musí presne spolupracovať s iným predmetom.|Bývam malý a často som vyrobený z kovu.|Po vložení do zámku môžem pomôcť odomknúť dvere.|Niekedy cestujem s podobnými predmetmi na spoločnom krúžku.|Aj veľmi malá vec môže rozhodnúť o vašom prístupe.",
 "People often check for me before leaving their home.|My shape must fit another object quite precisely.|I am small and often made out of metal.|After insertion into a lock I can unlock a door.|Sometimes I travel with similar objects on one ring.|Even a very small thing can determine your access."),
("ball","ball","loptička","ball","loptička,lopta","ball,small ball",32,
 "Pri hre sa často presúvam medzi viacerými ľuďmi.|Moja poloha sa môže zmeniť jediným pohybom ruky.|Môj tvar býva približne guľatý zo všetkých strán.|Môžete ma hodiť, chytiť alebo kotúľať po zemi.|Pri rôznych športoch sa moja veľkosť a povrch líšia.|Nemám jeden trvalý horný a jeden dolný koniec.",
 "During games I often move between several different people.|One movement of a hand can change my position.|My shape is approximately round from every side.|You can throw me, catch me, or roll me along.|My size and surface vary between different sports.|I have no permanent top and no permanent bottom."),
("scissors","scissors","nožnice","scissors","nožnice","scissors,pair of scissors",76,
 "Pomáham zmeniť veľký kus materiálu na menšie časti.|Pri práci sa moje dve časti pohybujú proti sebe.|Dva ostré okraje sú spojené pohyblivým stredovým bodom.|Môžete so mnou strihať papier alebo vhodnú látku.|Prsty sa pri používaní vkladajú do otvorov na držanie.|Oddelenie vzniká spoluprácou dvoch častí, nie iba jednej.",
 "I help turn a large piece of material into smaller pieces.|My two parts move against each other while working.|Two sharp edges meet around a moving central joint.|You can use me to cut paper or suitable fabric.|Your fingers go through openings used to hold me.|Separation happens through two parts cooperating rather than one."),
("fork","fork","vidlička","fork","vidlička","fork",42,
 "Pri prestretom stole mám svoje obvyklé miesto.|Pomáham premiestniť malé kúsky jedla smerom k ústam.|Na konci mojej rúčky je niekoľko úzkych hrotov.|Jedlo sa dá napichnúť na moje kovové zuby.|Často ma používate spolu s ďalším jedálenským príborom.|To, čo držím, nemusí ležať na súvislej ploche.",
 "I have a familiar place on a table set for a meal.|I help move small pieces of food towards your mouth.|Several narrow prongs sit at the end of my handle.|Food can be held by piercing it with my teeth.|I am often used alongside another piece of cutlery.|What I hold does not need a continuous supporting surface."),
("bowl","bowl","miska","bowl","miska,misa","bowl",45,
 "Pri príprave alebo podávaní jedla poskytujem vnútorný priestor.|Moje steny pomáhajú udržať obsah na jednom mieste.|Som otvorená hore a moje okraje sú zdvihnuté.|Môžete do mňa nasypať cereálie alebo naliať polievku.|Na stole zvyčajne stojím na svojej spodnej časti.|Na rozdiel od rovnej plochy viem zachytiť aj tekutinu.",
 "I provide space when food is prepared or served.|My walls help keep my contents in one place.|I am open at the top with raised sides.|You can put cereal in me or pour in soup.|I normally rest on my lower part on a table.|Unlike a flat surface I can also contain liquid."),
("plate","plate","tanier","plate","tanier","plate",None,
 "Pri jedle vytváram pre každého človeka vlastné miesto.|Môj obsah sa na mňa zvyčajne položí zhora.|Mám širokú strednú plochu a často nízky okraj.|Na môj povrch si môžete naservírovať hlavné jedlo.|Bývam položený priamo na stole pred sediacim človekom.|Sám nejem, ale počas jedla podporujem to, čo jete.",
 "At a meal I provide each person with their own place.|My contents are usually placed onto me from above.|I have a broad central surface and often a low rim.|You can serve a main meal onto my surface.|I usually lie on the table in front of someone.|I do not eat but support what you are eating."),
("remote","remote control","diaľkový ovládač","remote control","diaľkový ovládač,ovládač","remote,remote control",65,
 "Pomáham meniť správanie zariadenia, ku ktorému práve nejdete.|Môj účinok si často všimnete na vzdialenej obrazovke.|Na mojom povrchu býva niekoľko tlačidiel so symbolmi.|Môžete pomocou mňa meniť hlasitosť alebo televízny program.|Pri používaní ma často držíte v jednej ruke.|Malý pohyb prsta môže spôsobiť zmenu niekde inde.",
 "I change a device without you walking over to it.|You often notice my effect on a distant screen.|My surface often carries several buttons marked with symbols.|You can use me to change volume or television channels.|People often hold me in one hand while using me.|A small finger movement can cause a change elsewhere."),
("mouse","computer mouse","počítačová myš","computer mouse","myš,počítačová myš","mouse,computer mouse",64,
 "Na pracovnom stole pomáham komunikovať s digitálnym prostredím.|Pohyb vašej ruky sa prejaví na neďalekej obrazovke.|Bývam malý predmet s tlačidlami pod prstami.|Ovládam ukazovateľ a umožňujem vyberať položky kliknutím.|Často sa posúvam po rovnej podložke vedľa klávesnice.|Nemusíte sa dotknúť samotného obrázka, ktorý chcete vybrať.",
 "On a desk I help you interact with a digital environment.|Movements of your hand appear on a nearby screen.|I am a small object with buttons beneath your fingers.|I control a pointer and let you select items by clicking.|I often move across a flat surface beside typing keys.|You need not touch the image you want to select."),
("keyboard","keyboard","klávesnica","keyboard","klávesnica","keyboard,computer keyboard",66,
 "Pomáham odovzdávať text a príkazy elektronickému zariadeniu.|Moje jednotlivé časti sa stláčajú samostatne vašimi prstami.|Na širokom povrchu mám usporiadané rady označených tlačidiel.|Môžete na mne písať písmená, čísla a rôzne znaky.|Na väčšine mojich tlačidiel nájdete vytlačené značky.|Myšlienka sa môže zmeniť na riadok bez atramentu.",
 "I pass text and commands to an electronic device.|Your fingers press my individual parts one at a time.|Rows of labelled buttons are arranged across my surface.|You can type letters, numbers, and symbols using me.|Most of my buttons have their characters printed on them.|A thought can become a line without any ink."),
("laptop","laptop","notebook","laptop","notebook,prenosný počítač","laptop,notebook computer",63,
 "Pomáham pracovať s informáciami na rôznych miestach.|Často ma prenášate zatvorený a pri používaní otvoríte.|Moje dve hlavné časti sú spojené ohybným pántom.|Spájam obrazovku a klávesnicu v jednom prenosnom zariadení.|Pri práci môžem čerpať energiu zo zabudovanej batérie.|Pracovný priestor si so mnou môžete odniesť zo stola.",
 "I help you work with information in different places.|People often carry me closed and open me to work.|A hinge joins my two main sections together.|I combine a screen and typing keys in one portable device.|I can draw power from a built-in battery while working.|You can take a workspace away from its usual desk."),
("clock","clock","hodiny","clock","hodiny,budík","clock,alarm clock",74,
 "Pomáham ľuďom zosúladiť svoje plány počas celého dňa.|Moja informácia sa mení, aj keď stojím na mieste.|Môžem mať ciferník s ručičkami alebo číselný displej.|Ukazujem čas a niektoré verzie vedia aj zazvoniť.|Často ma nájdete na stene alebo na stolíku.|Dokážem oznámiť postup niečoho, čo nemôžete chytiť do ruky.",
 "I help people coordinate their plans throughout the day.|My information changes even when I remain in place.|I may have a dial with hands or a numerical display.|I show the time and some versions can ring.|You often find me on a wall or a table.|I describe the progress of something you cannot hold."),
("toothbrush","toothbrush","zubná kefka","toothbrush","zubná kefka,kefka na zuby","toothbrush",79,
 "Patrím medzi predmety používané pri každodennej osobnej hygiene.|Pri práci sa pohybujem po malej časti vášho tela.|Na jednom konci rukoväti mám skupinu jemných štetín.|Používate ma s pastou na čistenie zubov.|Po použití sa zvyčajne opláchnem čistou tečúcou vodou.|Pravidelná malá práca so mnou pomáha chrániť váš úsmev.",
 "I belong among objects used for everyday personal hygiene.|I work over a small area of your body.|A group of fine bristles sits on one end of my handle.|You use me with paste to clean your teeth.|After use I am usually rinsed with clean running water.|A small regular task with me helps protect your smile."),
("apple","apple","jablko","apple","jablko","apple",47,
 "Môžete ma nájsť medzi potravinami pripravenými na desiatu.|Pochádzam zo stromu a vo vnútri ukrývam semienka.|Mám šupku, ktorá môže mať rôzne farby.|Po zahryznutí býva moja dužina pevná a chrumkavá.|V mojom strede nájdete jadrovník s malými semenami.|To, čo ma chráni zvonka, sa často konzumuje so mnou.",
 "You may find me among foods packed for a snack.|I grow on a tree and contain seeds inside.|My skin can come in several different colours.|When bitten my flesh is often firm and crunchy.|A core containing small seeds lies near my centre.|What protects me outside is often eaten with me."),
("banana","banana","banán","banana","banán","banana",46,
 "Často sa prenášam ako rýchla desiata na cestu.|Moja jedlá časť je chránená vonkajším obalom.|Zvyčajne som podlhovastý a mám mierne zakrivený tvar.|Pred jedením zo mňa ľudia sťahujú hrubšiu šupku.|Po dozretí býva môj obal žltý a dužina mäkká.|Dostanete sa ku mne rozdelením obalu na dlhé pásy.",
 "I am often carried as a quick snack for a journey.|An outer covering protects my edible part.|I usually have a long and slightly curved shape.|People pull away my thick peel before eating me.|When ripe my covering is often yellow and flesh soft.|You reach my inside by opening the covering in strips."),
("orange","orange fruit","pomaranč","orange","pomaranč","orange",49,
 "Patrím medzi jedlé plody, ktoré rastú na stromoch.|Môj obal pomáha chrániť šťavnaté časti vo vnútri.|Mám približne guľatý tvar a výraznú citrusovú vôňu.|Po olúpaní ma môžete rozdeliť na jednotlivé mesiačiky.|Z mojej dužiny sa často vytláča sladkokyslá šťava.|Viacero malých oddelených častí sa ukrýva pod jedným obalom.",
 "I am an edible fruit that grows on trees.|My covering protects the juicy sections hidden inside.|I have a roughly round shape and a citrus smell.|After peeling me you can separate me into segments.|People often squeeze sweet and sour juice from my flesh.|Several separate pieces are hidden under a single covering."),
("backpack","backpack","batoh","backpack","batoh,ruksak","backpack,rucksack",24,
 "Pomáham prenášať potrebné veci medzi rôznymi miestami.|Vnútri poskytujem priestor a často aj menšie priehradky.|Na nosenie mávam dva popruhy určené na ramená.|Môžete ma niesť na chrbte do školy alebo na výlet.|Môj obsah sa často uzatvára pomocou zipsu.|Dokážem niesť náklad a pritom vám nechať voľné obe ruky.",
 "I help carry useful things between different places.|Inside I provide space and often smaller compartments.|I usually have two straps intended for your shoulders.|You can carry me on your back to school or on trips.|My contents are often secured by closing a zip.|I can carry a load while leaving both hands free."),
("glasses","glasses","okuliare","glasses","okuliare,slnečné okuliare","glasses,spectacles,sunglasses",None,
 "Používam sa v blízkosti tváre namiesto na pracovnom stole.|Moje časti musia zostať správne umiestnené pred očami.|Dve priehľadné alebo tónované plochy drží spoločný rám.|Niektoré verzie pomáhajú videniu a iné chránia pred svetlom.|Bočné časti sa opierajú o oblasť pri ušiach.|To, cez čo sa pozeráte, môže zmeniť váš pohľad.",
 "I am used close to the face rather than on a desk.|My parts must stay correctly positioned before the eyes.|One frame holds two transparent or tinted surfaces.|Some versions help vision while others protect against light.|Side pieces rest around the area near the ears.|What you look through can change how you see."),
("wallet","wallet","peňaženka","wallet","peňaženka","wallet,purse",None,
 "Pri odchode z domu ma ľudia často berú so sebou.|Pomáham udržať malé dôležité veci usporiadané pohromade.|Bývam malá a môžem mať priehradky rôznych veľkostí.|Často vo mne nosíte peniaze alebo platobné karty.|Moje rozmery zvyčajne umožňujú prenášanie vo vrecku alebo taške.|To, čo nosím, môže byť hodnotnejšie než môj vlastný materiál.",
 "People often take me along when leaving home.|I keep several small important things together and organised.|I am small and may have compartments of different sizes.|You often carry money or payment cards inside me.|My size usually lets me fit in a pocket or bag.|My contents can be worth more than my own material.")
]


def build():
    cards = []
    for id, visual, sk_name, en_name, sk_alias, en_alias, coco_id, sk, en in ROWS:
        sets = {}
        for level, indices in {"easy": [(3,4,2),(4,2,1),(2,3,0),(1,3,4)],
                               "normal": [(0,1,2),(1,2,3),(2,3,4),(3,4,5)],
                               "hard": [(5,0,1),(0,1,2),(1,2,3),(3,4,2)]}.items():
            sets[level] = {lang: [" ".join(facts.split("|")[i] for i in group) for group in indices]
                           for lang, facts in [("sk", sk), ("en", en)]}
        cards.append({"id": id, "visual_name": visual, "names": {"sk":sk_name,"en":en_name},
                      "answers":{"sk":sk_alias.split(","),"en":en_alias.split(",")},
                      "hints":sets["normal"], "difficulty_hints":{"easy":sets["easy"],"hard":sets["hard"]},
                      "recognition_status":"experimental", "coco_id":coco_id})
    target = Path(__file__).resolve().parents[1] / "catalog/objects.json"
    target.write_text(json.dumps({"review_status":"Authored category facts; human review and lab validation pending.","objects":cards}, ensure_ascii=False, indent=2)+"\n",encoding="utf-8")
    print("Built",len(cards),"bilingual cards with three-sentence hints.")


if __name__ == "__main__":
    build()
