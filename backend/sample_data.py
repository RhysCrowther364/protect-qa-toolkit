"""
Realistic Trados Enterprise SDLXLIFF sample (EN -> DE & EN -> FR patent claims/description)
for live demonstrations to Alan Price / EnTech & Protect LS stakeholders.
Demonstrates:
  - Accented European characters (ä, ö, ü, ß, é, è, ê, à, ç)
  - European decimals & thousands (1,250.50 -> 1.250,50) — valid localization NOT falsely flagged
  - Real numeric errors (250 -> 205) — accurately caught
  - Patent & European abbreviations (Fig., e.g., i.e., wt.%, No.)
  - CamelCase / chemical identifiers (mRNA, BioPolymer)
  - Reference numerals (10a, 102b) & symbols (≥, °C)
  - European brackets/quotes (« ») and inconsistencies
"""

SAMPLE_SDLXLIFF_NAME = "PCT_EP2026_004821_Demo_en-US_de-DE.sdlxliff"

SAMPLE_SDLXLIFF_XML = """<?xml version="1.0" encoding="utf-8"?>
<xliff xmlns="urn:oasis:names:tc:xliff:document:1.2"
       xmlns:sdl="http://sdl.com/FileTypes/SdlXliff/1.0"
       version="1.2">
  <file original="Patent_Claim_Set_Demo.docx" source-language="en-US" target-language="de-DE" datatype="x-sdlfilterframework2">
    <body>
      <group id="g1">
        <!-- Seg 1: Clean European decimal + valid German abbreviation (Fig. -> Abb., e.g. -> z.B.) -->
        <trans-unit id="tu1">
          <seg-source><mrk mtype="seg" mid="1">As shown in Fig. 1, the temperature is maintained at 1,250.50 °C (e.g., via an induction coil).</mrk></seg-source>
          <target><mrk mtype="seg" mid="1">Wie in Abb. 1 gezeigt, wird die Temperatur bei 1.250,50 °C gehalten (z.B. über eine Induktionsspule).</mrk></target>
          <sdl:seg-defs><sdl:seg id="1" conf="Translated"/></sdl:seg-defs>
        </trans-unit>

        <!-- Seg 2: Missing reference numeral 10a and altered number 250 -> 205 -->
        <trans-unit id="tu2">
          <seg-source><mrk mtype="seg" mid="2">The housing 10a comprises a sealing ring 102b rated for at least 250 bar.</mrk></seg-source>
          <target><mrk mtype="seg" mid="2">Das Gehäuse 10 umfasst einen Dichtungsring 102b, der für mindestens 205 bar ausgelegt ist.</mrk></target>
          <sdl:seg-defs><sdl:seg id="2" conf="Translated"/></sdl:seg-defs>
        </trans-unit>

        <!-- Seg 3: Missing ALL-CAPS acronym (MPEG / ÜBER) & CamelCase (mRNA) -->
        <trans-unit id="tu3">
          <seg-source><mrk mtype="seg" mid="3">The mRNA formulation is encoded using the MPEG standard and stored in a BioPolymer matrix.</mrk></seg-source>
          <target><mrk mtype="seg" mid="3">Die RNA-Formulierung wird nach dem Standard kodiert und in einer Biopolymer-Matrix gelagert.</mrk></target>
          <sdl:seg-defs><sdl:seg id="3" conf="Draft"/></sdl:seg-defs>
        </trans-unit>

        <!-- Seg 4: Missing abbreviation (wt.%) and symbol (≥) -->
        <trans-unit id="tu4">
          <seg-source><mrk mtype="seg" mid="4">Preferably, the composition contains ≥ 15 wt.% of an active pharmaceutical ingredient (i.e., compound A).</mrk></seg-source>
          <target><mrk mtype="seg" mid="4">Vorzugsweise enthält die Zusammensetzung 15 Prozent eines pharmazeutischen Wirkstoffs (Verbindung A).</mrk></target>
          <sdl:seg-defs><sdl:seg id="4" conf="Translated"/></sdl:seg-defs>
        </trans-unit>

        <!-- Seg 5: Target inconsistency pair (1 of 2) -->
        <trans-unit id="tu5">
          <seg-source><mrk mtype="seg" mid="5">A method for manufacturing a semiconductor wafer.</mrk></seg-source>
          <target><mrk mtype="seg" mid="5">Verfahren zur Herstellung eines Halbleiterwafers.</mrk></target>
          <sdl:seg-defs><sdl:seg id="5" conf="Translated"/></sdl:seg-defs>
        </trans-unit>

        <!-- Seg 6: Target inconsistency pair (2 of 2) -->
        <trans-unit id="tu6">
          <seg-source><mrk mtype="seg" mid="6">A method for manufacturing a semiconductor wafer.</mrk></seg-source>
          <target><mrk mtype="seg" mid="6">Ein Verfahren zum Produzieren einer Halbleiterscheibe.</mrk></target>
          <sdl:seg-defs><sdl:seg id="6" conf="Translated"/></sdl:seg-defs>
        </trans-unit>

        <!-- Seg 7: Unbalanced European quotes & duplicate space & numeric range -->
        <trans-unit id="tu7">
          <seg-source><mrk mtype="seg" mid="7">The reaction runs at 20–40 °C for 5–10 hours under «inert» atmosphere.</mrk></seg-source>
          <target><mrk mtype="seg" mid="7">Die Reaktion läuft bei 20–45 °C  für 5–10 Stunden unter «inerter Atmosphäre ab..</mrk></target>
          <sdl:seg-defs><sdl:seg id="7" conf="Translated"/></sdl:seg-defs>
        </trans-unit>

        <!-- Seg 8: Untranslated segment -->
        <trans-unit id="tu8">
          <seg-source><mrk mtype="seg" mid="8">The controller is configured to terminate heating when the threshold is exceeded.</mrk></seg-source>
          <target><mrk mtype="seg" mid="8"></mrk></target>
          <sdl:seg-defs><sdl:seg id="8" conf="NotTranslated"/></sdl:seg-defs>
        </trans-unit>

        <!-- Seg 9: Locked clean segment (tests Skip Locked toggle) -->
        <trans-unit id="tu9">
          <seg-source><mrk mtype="seg" mid="9">PCT Patent Application No. 2026/004821 — Claims 1–12.</mrk></seg-source>
          <target><mrk mtype="seg" mid="9">PCT-Patentanmeldung Nr. 2026/004821 — Ansprüche 1–12.</mrk></target>
          <sdl:seg-defs><sdl:seg id="9" conf="ApprovedTranslation" locked="true"/></sdl:seg-defs>
        </trans-unit>

        <!-- Seg 10: Clean accented German & French segment (proves zero false positives on clean segments) -->
        <trans-unit id="tu10">
          <seg-source><mrk mtype="seg" mid="10">The cooling chamber comprises a heat exchanger (No. 42) with an efficiency of 98.5%.</mrk></seg-source>
          <target><mrk mtype="seg" mid="10">Die Kühlkammer umfasst einen Wärmetauscher (Nr. 42) mit einem Wirkungsgrad von 98,5 %.</mrk></target>
          <sdl:seg-defs><sdl:seg id="10" conf="ApprovedTranslation"/></sdl:seg-defs>
        </trans-unit>
      </group>
    </body>
  </file>
</xliff>
""".encode("utf-8")
