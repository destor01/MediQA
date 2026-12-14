"""Protocolos de QA precargados — transcripción literal de las secciones 5.5 a 5.9
del documento MediQA (v3.0, vigentes en v4.0), con los patrones del motor de reglas añadidos.

Formato de cada criterio:
    (codigo, bloque, texto, categoria, segun_aplica, patrones, patron_aplica)

`categoria` ∈ obligatorio | opcional | critico      (RF-32)
`patrones`  → evidencia que el motor busca en la transcripción
`patron_aplica` → condición que vuelve exigible un criterio «según aplique»
"""

FARMACOLOGICO = r"\bmg\b|miligramo|le\s+voy\s+a\s+indicar|\btome\b|\bapliqu|comprimid|tablet|receta"

# --------------------------------------------------------------------------
# 5.5 Protocolo general de teleconsulta
# --------------------------------------------------------------------------
GENERAL = [
    ("G-01", "Identificación", "Confirmar identidad del paciente.", "obligatorio", False,
     r"confirma\s+su\s+nombre|me\s+confirma\s+su|fecha\s+de\s+nacimiento|su\s+nombre\s+completo", None),
    ("G-02", "Apertura", "Identificar o confirmar el motivo principal de consulta.", "obligatorio", False,
     r"motivo\s+de\s+la\s+consulta|que\s+l[oa]\s+trae|en\s+que\s+puedo\s+ayudar|cuenteme\s+que", None),
    ("G-03", "Antecedentes", "Revisar antecedentes relevantes para el motivo de consulta.", "opcional", True,
     r"antecedent|enfermedad\s+cronica|ya\s+le\s+han\s+diagnostic|padece\s+de", None),
    ("G-04", "Medicamentos", "Consultar medicamentos actuales cuando puedan afectar la atención.", "opcional", True,
     r"ha\s+tomado\s+alg|esta\s+tomando|algun\s+medicamento|medida\s+para\s+el\s+malestar", None),
    ("G-05", "Alergias", "Verificar alergias relevantes, especialmente si se considerará medicación.",
     "critico", True, r"alergi", FARMACOLOGICO),
    ("G-06", "Seguridad", "Evaluar signos o síntomas de alarma pertinentes.", "critico", False,
     r"signos?\s+de\s+alarma|dificultad\s+para\s+respirar|no\s+puede\s+tragar|senales\s+de\s+alarma", None),
    ("G-07", "Modalidad", "Determinar si el caso puede continuar mediante telemedicina o requiere atención presencial.",
     "critico", False, r"telemedicina|de\s+forma\s+presencial|atencion\s+presencial|derivar|referir", None),
    ("G-08", "Plan", "Registrar y explicar las indicaciones o plan de manejo.", "obligatorio", False,
     r"le\s+voy\s+a\s+indicar|\btome\b|cada\s+\d+\s+hora|cada\s+\w+\s+horas|durante\s+\d+\s+dia|el\s+plan\s+es|continue\s+con", None),
    ("G-09", "Comprensión", "Confirmar que el paciente comprendió las indicaciones principales.", "obligatorio", False,
     r"me\s+puede\s+repetir|rep[ií]tame|como\s+(lo\s+)?va\s+a\s+tomar|conf[ií]rmeme", None),
    ("G-10", "Seguimiento", "Definir seguimiento, próximo control o condiciones para volver a consultar.",
     "obligatorio", False, r"control\s+en|la?\s+agendo\s+para|seguimiento|proximo\s+control|si\s+no\s+mejora", None),
    ("G-11", "Cierre", "Realizar un cierre apropiado y confirmar próximos pasos.", "obligatorio", False,
     r"que\s+este\s+bien|nos\s+vemos|hasta\s+luego|cuidese|alguna\s+duda", None),
]

# --------------------------------------------------------------------------
# 5.6 Checklist TC-01 · enfermedad común / síntomas leves
# --------------------------------------------------------------------------
TC01 = [
    ("EC-01", "Motivo", "Motivo principal y síntoma predominante identificados.", "obligatorio", False,
     r"motivo\s+de\s+la\s+consulta|que\s+l[oa]\s+trae|en\s+que\s+puedo\s+ayudar", None),
    ("EC-02", "Inicio", "Fecha aproximada de inicio de los síntomas.", "obligatorio", False,
     r"desde\s+hace\s+cuant|desde\s+cuando|cuando\s+(empezaron|comenzaron|iniciaron)", None),
    ("EC-03", "Evolución", "Evolución de los síntomas.", "obligatorio", False,
     r"como\s+han\s+evolucionado|ha\s+ido\s+mejorando|empeorando|evolucion", None),
    ("EC-04", "Intensidad", "Intensidad o frecuencia cuando sea pertinente.", "opcional", True,
     r"que\s+tan\s+intenso|del\s+uno\s+al\s+diez|con\s+que\s+frecuencia|escala\s+de", None),
    ("EC-05", "Síntomas", "Síntomas asociados relevantes.", "opcional", True,
     r"otros\s+sintomas|sintomas\s+asociados|ha\s+notado\s+otro", None),
    ("EC-06", "Antecedentes", "Antecedentes relacionados con el cuadro.", "opcional", True,
     r"antecedente|enfermedad\s+cronica|ya\s+le\s+han\s+diagnostic", None),
    ("EC-07", "Medicación previa", "Medicamentos o medidas utilizadas previamente.", "opcional", True,
     r"ha\s+tomado\s+alg|medida\s+para\s+el\s+malestar|esta\s+tomando", None),
    ("EC-08", "Alergias", "Alergias verificadas cuando se considere tratamiento farmacológico.",
     "critico", True, r"alergi", FARMACOLOGICO),
    ("EC-09", "Signos de alarma", "Signos de alarma pertinentes evaluados.", "critico", False,
     r"signos?\s+de\s+alarma|dificultad\s+para\s+respirar|no\s+puede\s+tragar", None),
    ("EC-10", "Modalidad", "Determinación de que la modalidad remota es adecuada o necesidad de derivación.",
     "critico", False, r"telemedicina|de\s+forma\s+presencial|atencion\s+presencial|derivar", None),
    ("EC-11", "Indicaciones", "Indicaciones o tratamiento explicados.", "obligatorio", False,
     r"le\s+voy\s+a\s+indicar|\btome\b|cada\s+\d+\s+hora|durante\s+\d+\s+dia", None),
    ("EC-12", "Criterios de retorno", "Criterios para solicitar atención presencial o volver a consultar.",
     "obligatorio", False, r"busque\s+atencion\s+presencial|volver\s+a\s+consultar|si\s+no\s+mejora|de\s+inmediato", None),
    ("EC-13", "Comprensión", "Comprensión del paciente confirmada.", "obligatorio", False,
     r"me\s+puede\s+repetir|rep[ií]tame|como\s+(lo\s+)?va\s+a\s+tomar|conf[ií]rmeme", None),
    ("EC-14", "Seguimiento", "Seguimiento definido cuando corresponda.", "obligatorio", False,
     r"control\s+en|la?\s+agendo\s+para|seguimiento|proximo\s+control", None),
]

# --------------------------------------------------------------------------
# 5.7 Checklist TC-02 · seguimiento médico
# --------------------------------------------------------------------------
TC02 = [
    ("SG-01", "Diagnóstico previo", "Diagnóstico o motivo de seguimiento previo identificado.", "obligatorio", False,
     r"la\s+vez\s+pasada|consulta\s+anterior|diagnostic|veniamos\s+manejando|control\s+de", None),
    ("SG-02", "Plan previo", "Tratamiento o indicaciones anteriores identificados.", "obligatorio", False,
     r"le\s+habia\s+indicado|el\s+tratamiento\s+que|estaba\s+tomando|la\s+indicacion\s+anterior", None),
    ("SG-03", "Adherencia", "Adherencia o cumplimiento del plan previo evaluado cuando corresponda.",
     "opcional", True, r"lo\s+tomo|se\s+lo\s+tomo|cumplio|olvido\s+alguna|adherenc|todos\s+los\s+dias", None),
    ("SG-04", "Evolución", "Evolución desde la consulta anterior.", "obligatorio", False,
     r"como\s+ha\s+seguido|como\s+se\s+ha\s+sentido|ha\s+mejorado|como\s+evoluciono", None),
    ("SG-05", "Cambios", "Cambios o nuevos síntomas documentados.", "obligatorio", False,
     r"algo\s+nuevo|nuevos\s+sintomas|algun\s+cambio|ha\s+notado\s+algo", None),
    ("SG-06", "Efectos adversos", "Posibles efectos adversos consultados cuando aplique.", "opcional", True,
     r"efecto\s+(adverso|secundario)|le\s+cayo\s+mal|molestia\s+con\s+el\s+medicamento|reaccion", FARMACOLOGICO),
    ("SG-07", "Signos de alarma", "Signos de alarma pertinentes evaluados.", "critico", False,
     r"signos?\s+de\s+alarma|dificultad\s+para\s+respirar|dolor\s+en\s+el\s+pecho", None),
    ("SG-08", "Continuidad", "Continuidad, ajuste o necesidad de valoración presencial documentada por el médico.",
     "critico", False, r"vamos\s+a\s+continuar|voy\s+a\s+ajustar|de\s+forma\s+presencial|mantenemos\s+el\s+tratamiento", None),
    ("SG-09", "Indicaciones", "Indicaciones actuales explicadas.", "obligatorio", False,
     r"le\s+voy\s+a\s+indicar|\btome\b|cada\s+\d+\s+hora|durante\s+\d+\s+dia|continue\s+con", None),
    ("SG-10", "Próximo control", "Próximo seguimiento definido.", "obligatorio", False,
     r"control\s+en|la?\s+agendo\s+para|nos\s+vemos\s+en|proximo\s+control", None),
    ("SG-11", "Comprensión", "Comprensión del paciente confirmada.", "obligatorio", False,
     r"me\s+puede\s+repetir|rep[ií]tame|como\s+(lo\s+)?va\s+a\s+tomar|conf[ií]rmeme", None),
]

# --------------------------------------------------------------------------
# 5.8 Checklist TC-03 · revisión de resultados
# --------------------------------------------------------------------------
TC03 = [
    ("RR-01", "Estudio", "Examen, estudio o resultado identificado.", "obligatorio", False,
     r"el\s+examen|los\s+resultados|el\s+estudio|la\s+radiografia|el\s+laboratorio", None),
    ("RR-02", "Fecha", "Fecha del estudio o resultado registrada o confirmada.", "obligatorio", False,
     r"cuando\s+se\s+lo\s+(hizo|realizo)|con\s+fecha|del\s+dia|se\s+lo\s+hicieron\s+el", None),
    ("RR-03", "Indicación", "Motivo por el cual fue solicitado identificado.", "obligatorio", False,
     r"por\s+que\s+se\s+lo\s+(pidieron|solicitaron)|se\s+lo\s+indicaron\s+por|el\s+motivo\s+del\s+examen", None),
    ("RR-04", "Revisión", "Resultado revisado por el médico.", "critico", False,
     r"estoy\s+viendo|aqui\s+veo|revise\s+sus?\s+resultado|en\s+el\s+reporte\s+dice", None),
    ("RR-05", "Interpretación", "Interpretación o explicación proporcionada al paciente.", "obligatorio", False,
     r"esto\s+significa|quiere\s+decir\s+que|le\s+explico\s+que|el\s+valor\s+esta", None),
    ("RR-06", "Indicaciones", "Indicaciones derivadas del resultado registradas.", "obligatorio", False,
     r"le\s+voy\s+a\s+indicar|vamos\s+a\s+\w+|\btome\b|debera", None),
    ("RR-07", "Estudios adicionales", "Necesidad de estudios adicionales evaluada cuando corresponda.",
     "opcional", True, r"otro\s+examen|estudio\s+adicional|vamos\s+a\s+pedir|repetir\s+el\s+examen", None),
    ("RR-08", "Derivación", "Necesidad de consulta presencial o referencia evaluada.", "critico", False,
     r"de\s+forma\s+presencial|referir|derivar|con\s+el\s+especialista|no\s+es\s+necesario\s+que\s+venga", None),
    ("RR-09", "Próximos pasos", "Próximos pasos explicados.", "obligatorio", False,
     r"proxim|el\s+siguiente\s+paso|seguimiento|control\s+en", None),
    ("RR-10", "Comprensión", "Comprensión del paciente confirmada.", "obligatorio", False,
     r"me\s+puede\s+repetir|rep[ií]tame|conf[ií]rmeme|entendi[oó]\s+bien", None),
]

# --------------------------------------------------------------------------
# 5.9 Checklist TC-04 · renovación o continuidad de tratamiento
# --------------------------------------------------------------------------
TC04 = [
    ("RT-01", "Indicación previa", "Diagnóstico o indicación previa confirmada.", "obligatorio", False,
     r"diagnostic|la\s+indicacion\s+previa|el\s+tratamiento\s+que\s+tiene|viene\s+manejando", None),
    ("RT-02", "Tratamiento actual", "Tratamiento actual, dosis y frecuencia revisados.", "obligatorio", False,
     r"\bmg\b|que\s+dosis|cada\s+cuanto\s+lo\s+toma|la\s+frecuencia", None),
    ("RT-03", "Adherencia", "Adherencia evaluada.", "obligatorio", False,
     r"lo\s+ha\s+tomado|se\s+le\s+ha\s+olvidado|adherenc|todos\s+los\s+dias", None),
    ("RT-04", "Cambios", "Cambios clínicos relevantes consultados.", "obligatorio", False,
     r"algun\s+cambio|algo\s+nuevo|se\s+ha\s+sentido\s+diferente|ha\s+notado", None),
    ("RT-05", "Efectos adversos", "Efectos adversos o problemas relacionados consultados cuando corresponda.",
     "opcional", True, r"efecto\s+(adverso|secundario)|le\s+ha\s+caido\s+mal|molestia\s+con\s+el\s+medicamento", FARMACOLOGICO),
    ("RT-06", "Signos de alarma", "Signos de alarma pertinentes evaluados.", "critico", False,
     r"signos?\s+de\s+alarma|dificultad\s+para\s+respirar|dolor\s+en\s+el\s+pecho", None),
    ("RT-07", "Decisión médica", "Médico determina y documenta si procede continuar el tratamiento.",
     "critico", False, r"vamos\s+a\s+continuar|procede\s+continuar|mantenemos\s+(el|la)|voy\s+a\s+renovar", None),
    ("RT-08", "Período", "Período o condiciones de continuidad definidos.", "obligatorio", False,
     r"por\s+\w+\s+(mes|meses|semanas|dias)|durante\s+\w+\s+(mes|meses|semanas|dias)|hasta\s+el|durante\s+\d+", None),
    ("RT-09", "Control presencial", "Necesidad de control presencial o estudios evaluada.", "critico", False,
     r"de\s+forma\s+presencial|examen\s+de\s+control|laboratorio|no\s+es\s+necesario\s+que\s+venga", None),
    ("RT-10", "Seguimiento", "Seguimiento definido.", "obligatorio", False,
     r"control\s+en|la?\s+agendo\s+para|proximo\s+control|nos\s+vemos\s+en", None),
    ("RT-11", "Comprensión", "Comprensión del paciente confirmada.", "obligatorio", False,
     r"me\s+puede\s+repetir|rep[ií]tame|como\s+(lo\s+)?va\s+a\s+tomar|conf[ií]rmeme", None),
]

TIPOS = [
    ("TC-01", "Enfermedad común / síntomas leves",
     "Orientación y evaluación remota inicial de síntomas que no presenten criterios evidentes de "
     "emergencia y que, a juicio del profesional, puedan abordarse mediante teleconsulta.", TC01),
    ("TC-02", "Seguimiento médico",
     "Revisión de evolución, respuesta a indicaciones o continuidad de un caso previamente atendido.", TC02),
    ("TC-03", "Revisión de resultados",
     "Revisión de resultados o informes previamente disponibles y definición de indicaciones o "
     "necesidad de atención adicional.", TC03),
    ("TC-04", "Renovación o continuidad de tratamiento",
     "Evaluación de continuidad de un tratamiento existente cuando el médico determine que puede "
     "gestionarse de forma remota.", TC04),
]
