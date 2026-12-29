# Verificación catálogo Aulacem (28/11/2026)

Validado contra el buscador interno (aulacem.es/?s=...) y el catálogo de Medicina completo.

- **Genética/genómica**: SOLO 1 curso real — *Medicina regenerativa y terapias avanzadas: células madre y edición genética* (100 h, 9,3 cr CFC). Resto = falsos positivos (fibrosis quística, RGPD).
- **Bioinformática**: 0 resultados (literal "ningún contenido coincide").
- **Neuropediatría / EEG / neuroimagen / child neurology**: no hay curso de 100 h en el catálogo. Continuum-AEP es CFC pero sus cursos son 25-50 h (no alcanzan los 2 pts de ≥100 h).
- **IA**: 2 cursos de 100 h — "Hacia un futuro inteligente en salud" (DL, ciencia de datos, radiomics; 11 cr) e "Iniciación a la IA en imagen" (ML/DL, radiomics; 10 cr).
- **Gestión/ordenación sanitaria**: el curso a ese nombre ("Gestión de recursos, procesos y servicios sanitarios", 150 h/6 ECTS) es **título ECTS de la Universidad Católica de Ávila, SIN CFC** — variaciones vacías (sin expediente) → no puntúa solo. La vía CFC garantizada para el campo directivo es **"La calidad en el ámbito sanitario: fundamentos y herramientas"** (100 h, 9,4 cr CFC, 50 €) — y *calidad* está explícitamente en la lista genérica 9.10, igual de puntuable que gestión. Cuando pidan gestión/ordenación a precio barato, ofrece el de calidad como sustituto CFC en vez de recomendar el ECTS de UCAV.

## Receta de vetting de compra (reutilizable, antes de recomendar matrícula)

Para cualquier curso de Aulacem (y por extensión cualquier CFC de plataforma) antes de darlo por comprable:

1. **Comprobar que hay una EDICIÓN FUTURA matriculable.** El desplegable de edición de la ficha lista TODAS (pasadas y futuras); un curso puede mostrar "matrícula abierta" y aun así tener SOLO ediciones pasadas (ej. el de calidad sanitaria y el de neuro-RM estaban agotados el 28/11/2026). Regla: la fecha FIN de la edición elegida debe ser futura, no solo constar en el selector. Un diploma cuya fecha de edición ya pasó no sirve para la ventana móvil.
2. **Distinguir la SERIE del producto por la acreditación, no por el temario.** Las páginas muestran dos series distintas:
   - **Serie CFC** = "N CRÉDITOS CFC ... acreditada por la Comisión de Formación Continuada de la Comunidad Valenciana" → puntúa. El diploma lleva expediente `16\d{8,12}[A-Za-z]` (verificar en el JSON de variaciones o en el diploma ejemplo).
   - **Serie ECTS-universitaria** = "Curso Universitario ... N ECTS, acreditado por [universidad privada]" (UCAV/UTAMED) → NO puntúa solo; solo si lo cubre además un CFC/plan de escuela pública. Su `variation_description` está vacía (sin expediente).
   Navegar a la ficha del producto (no basta el resultado de búsqueda, que no revela la serie).
3. **Pase 1/2 de un mismo curso (ej. metodología PBE Parte 1 + Parte 2):** pueden ser una sola actividad dividida. Antes de asumir 2+2 pts, confirmar por escrito que cada parte tiene EXPEDIENTE CFC independiente; si es un expediente único dividido, el tribunal barema la duración total (≈1 curso) y 2 certificados valen lo que uno solo.
4. **Confirmar por escrito el nº de expediente CFC de la edición concreta** (no del diploma ejemplo) + que el certificado mostrará horas/entidad/fechas/logo/expediente antes de pagar (regla 10.3.2 c; lección 2022: sin expediente = 0).

Conclusión: Aulacem da IA + genética tangencial, NO genómica de datos, bioinformática ni neuropediatría/EEG. Máximo a 100 h/CFC barato = pack IA + edición genética (3 cursos ≈ 6/8 del bloque 3.3, ~127 € con cupón BLACKFRIDAY26 = 15 % desc.). Genómica/bioinformática real vive en el máster oficial (bloque académico), no en curso CFC de 50 €.

Pitfall herramientas: el buscador web de Hermes devolvió vacío en todas las consultas ese día; Google/DDG/Bing dan captcha desde esta red y el RUCT ignora query GET (requiere POST con sesión). Para verificar másteres oficiales ir al RUCT con POST real o a universidades directas.
