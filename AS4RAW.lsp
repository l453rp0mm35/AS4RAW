;;; ============================================================================
;;; AS4RAW.lsp 1.1.1 - survey data -> ArchSurv point list, for AS4CAD
;;; MIT licence - https://github.com/l453rp0mm35/AS4RAW
;;;
;;; What AS4RAW does in AS4CAD
;;;   AS4RAW is the step before AS4IMPORT. AS4IMPORT reads a finished ArchSurv
;;;   point list (point_ID,x,y,z,code); AS4RAW makes that list from the file
;;;   the total station writes. It restores the leading zeros GSI drops
;;;   (37A03005 -> 0037A03005), finds out where Leica code lines belong,
;;;   computes points from angles and distances where a file has none, and
;;;   lists every line it cannot use instead of stopping. Long IDs (feature
;;;   4-6 digits, sequence number 3-6 digits, e.g. 12345A71078453) are kept
;;;   as they are.
;;;
;;;   Works with every AS4CAD version. With AS4CAD 1.3.8 or later, Import names
;;;   the survey file as originfile and applies a NAME_void.csv next to it;
;;;   long IDs need AS4CAD 1.3.8 or later on import.
;;;
;;; Command AS4RAW
;;;   1. Pick the file: Leica GSI8/GSI16 (.gsi), Leica IDX (.idx), Sokkia
;;;      SDR33 (.sdr), Nikon RAW (.raw), Carlson RW5 (.rw5) or delimited text
;;;      (.csv .txt .asc). The format is recognised from the content.
;;;   2. Leica GSI only: where code lines belong - Detect finds out.
;;;      Text without header row only: column order PENZD or PNEZD.
;;;   3. Only ArchSurv IDs: Yes keeps stations and ArchSurv IDs only.
;;;   4. Output:
;;;        Import - straight into the drawing with AS4IMPORT (no file kept)
;;;        Save   - save the point list as CSV where you choose (with the
;;;                 header row point_ID,x,y,z,code - the same file the
;;;                 AS4RAW desktop program writes; AS4QGIS reads it too)
;;;        Both   - save the CSV where you choose and import the points
;;;        Reimport - only with AS4CAD's AS4REIMPORT: replaces every object
;;;                 imported from this survey file before, then imports
;;;      Import and Both need AS4IMPORT (AS4CAD.lsp loaded); without it the
;;;      CSV is saved.
;;;   The report lists every line that was left out, with its line number.
;;;
;;; Platform rules (same as AS4CAD.lsp): standard AutoLISP only - no vl-/vla-
;;; functions, no ActiveX, no DCL; the same on AutoCAD (Windows, macOS) and
;;; BricsCAD. Prompts contain no angle brackets except real defaults.
;;; ============================================================================

(setq *AS4R:VERSION* "1.1.1")
(if (not *AS4R:CODEMODE*) (setq *AS4R:CODEMODE* "Detect"))
(if (not *AS4R:ORDER*) (setq *AS4R:ORDER* "PENZD"))
;; *AS4R:NOPAD* T = keep IDs as in the file, *AS4R:NOSTATIONS* T = no station
;; rows, *AS4R:AS4ONLY* T = only ArchSurv IDs and stations (all nil by default)

;; -----------------------------------------------------------------------
;; strings
;; -----------------------------------------------------------------------

(defun AS4R:ws-p (c) (member c (list " " "\t" "\r" "\n")))

(defun AS4R:trim (s)
  (while (and (> (strlen s) 0) (AS4R:ws-p (substr s 1 1))) (setq s (substr s 2)))
  (while (and (> (strlen s) 0) (AS4R:ws-p (substr s (strlen s) 1)))
    (setq s (substr s 1 (1- (strlen s))))
  )
  s
)

;; trims blanks, then double quotes at both ends
(defun AS4R:unquote (s)
  (setq s (AS4R:trim s))
  (while (and (> (strlen s) 0) (= (substr s 1 1) "\"")) (setq s (substr s 2)))
  (while (and (> (strlen s) 0) (= (substr s (strlen s) 1) "\""))
    (setq s (substr s 1 (1- (strlen s))))
  )
  s
)

(defun AS4R:starts (s pre) (= (substr s 1 (strlen pre)) pre))

;; last position of the character c in s, or (strlen s) + 1
(defun AS4R:rfind (s c / i r)
  (setq i (strlen s) r nil)
  (while (and (not r) (> i 0)) (if (= (substr s i 1) c) (setq r i)) (setq i (1- i)))
  (if r r (1+ (strlen s)))
)

;; position of sub in s (1-based) or nil
(defun AS4R:find (s sub / i n m r)
  (setq i 1 n (strlen s) m (strlen sub) r nil)
  (while (and (not r) (<= (+ i m -1) n))
    (if (= (substr s i m) sub) (setq r i))
    (setq i (1+ i))
  )
  r
)

(defun AS4R:digit-p (c) (and (= (strlen c) 1) (>= (ascii c) 48) (<= (ascii c) 57)))

(defun AS4R:all-digits (s / i ok)
  (setq i 1 ok (> (strlen s) 0))
  (while (and ok (<= i (strlen s)))
    (if (not (AS4R:digit-p (substr s i 1))) (setq ok nil))
    (setq i (1+ i))
  )
  ok
)

(defun AS4R:letter-p (c / a)
  (setq a (ascii (strcase c)))
  (and (= (strlen c) 1) (>= a 65) (<= a 90))
)

;; exact split on a one-character delimiter (empty fields kept)
(defun AS4R:split (s d / out cur i c)
  (setq out '() cur "" i 1)
  (while (<= i (strlen s))
    (setq c (substr s i 1))
    (if (= c d)
      (setq out (cons cur out) cur "")
      (setq cur (strcat cur c))
    )
    (setq i (1+ i))
  )
  (reverse (cons cur out))
)

;; split on runs of blanks/tabs
(defun AS4R:words (s / out cur i c)
  (setq out '() cur "" i 1)
  (while (<= i (strlen s))
    (setq c (substr s i 1))
    (if (member c (list " " "\t"))
      (progn (if (/= cur "") (setq out (cons cur out))) (setq cur ""))
      (setq cur (strcat cur c))
    )
    (setq i (1+ i))
  )
  (if (/= cur "") (setq out (cons cur out)))
  (reverse out)
)

;; delimiter characters inside an ID/code would shift AS4IMPORT's columns
(defun AS4R:clean (s / out i c)
  (setq out "" i 1)
  (while (<= i (strlen s))
    (setq c (substr s i 1))
    (setq out (strcat out (if (member c (list "," ";" "|" "\t")) "_" c)))
    (setq i (1+ i))
  )
  out
)

(defun AS4R:strip-ext (path / i pos c)
  (setq i (strlen path) pos nil)
  (while (and (> i 0) (not pos))
    (setq c (substr path i 1))
    (cond ((= c ".") (setq pos i)) ((member c (list "\\" "/")) (setq i 0)))
    (setq i (1- i))
  )
  (if pos (substr path 1 (1- pos)) path)
)

(defun AS4R:ext (path / b)
  (setq b (AS4R:strip-ext path))
  (strcase (substr path (1+ (strlen b))) T)
)

(defun AS4R:basename (path / i pos)
  (setq i (strlen path) pos nil)
  (while (and (> i 0) (not pos))
    (if (member (substr path i 1) (list "\\" "/")) (setq pos i))
    (setq i (1- i))
  )
  (if pos (substr path (1+ pos)) path)
)

;; number from text ("." or "," as decimal sign) or nil
;; accepted: [+-] digits [. digits] [e [+-] digits], at least one digit
(defun AS4R:num (s / i n c st dig ok)
  (setq s (AS4R:trim s) i 1 n (strlen s) st 0 dig nil ok (> n 0))
  ;; st: 0 start, 1 sign, 2 integer part, 3 fraction, 4 e, 5 e-sign, 6 exponent
  (while (and ok (<= i n))
    (setq c (substr s i 1))
    (cond
      ((AS4R:digit-p c)
        (if (<= st 3) (setq dig T st (if (<= st 2) 2 3)) (setq st 6)))
      ((member c (list "+" "-"))
        (cond ((= st 0) (setq st 1)) ((= st 4) (setq st 5)) (t (setq ok nil))))
      ((member c (list "." ","))
        (if (<= st 2)
          (setq st 3 s (strcat (substr s 1 (1- i)) "." (substr s (1+ i))))
          (setq ok nil)))
      ((and (member c (list "e" "E")) dig (<= st 3)) (setq st 4))
      (t (setq ok nil))
    )
    (setq i (1+ i))
  )
  (if (and ok dig (member st (list 2 3 6))) (atof s))
)

(defun AS4R:num0 (s / v) (if (setq v (AS4R:num s)) v 0.0))

;; number of digits before the first non-digit (= the container letter in
;; an ArchSurv ID)
(defun AS4R:lead-digits (pid / p)
  (setq p 1)
  (while (and (<= p (strlen pid)) (AS4R:digit-p (substr pid p 1))) (setq p (1+ p)))
  (1- p)
)

;; true for the ArchSurv shape with a feature of fmin..6 digits: digits,
;; 1 letter, then 5 to 8 digits (2-digit shape type + 3- to 6-digit
;; sequence number)
(defun AS4R:as4-shape-p (pid fmin / n f rest)
  (setq n (strlen pid) f (AS4R:lead-digits pid))
  (and (>= f fmin) (<= f 6) (< f n)
       (AS4R:letter-p (substr pid (1+ f) 1))
       (setq rest (substr pid (+ f 2)))
       (>= (strlen rest) 5) (<= (strlen rest) 8)
       (AS4R:all-digits rest))
)

;; '37A03005' -> '0037A03005': the feature of an ID of the ArchSurv shape
;; is padded to 4 digits; everything else (and every longer ID) unchanged
(defun AS4R:restore-id (pid)
  (if (and (AS4R:as4-shape-p pid 0) (< (AS4R:lead-digits pid) 4))
    (progn (while (< (AS4R:lead-digits pid) 4) (setq pid (strcat "0" pid))) pid)
    pid
  )
)

;; a complete ArchSurv ID: 4-6 digits, 1 letter, 2-digit shape type,
;; 3- to 6-digit sequence number (0037A03005, 12345A71078453)
(defun AS4R:as4-full-p (pid) (AS4R:as4-shape-p pid 4))

;; the feature part of an ArchSurv ID (the digits before the letter)
(defun AS4R:feature (pid) (substr pid 1 (AS4R:lead-digits pid)))

;; -----------------------------------------------------------------------
;; angles
;; -----------------------------------------------------------------------

(defun AS4R:floor (x) (- x (rem x 1.0)))                 ;; x >= 0
(defun AS4R:gon (v) (* v (/ pi 200.0)))
(defun AS4R:mil (v) (* v (/ pi 3200.0)))

;; packed sexagesimal DDD.MMSSss -> radians
(defun AS4R:dms (v / neg deg rest mins secs r)
  (setq neg (< v 0.0) v (abs v))
  (setq deg (AS4R:floor v))
  (setq rest (/ (AS4R:floor (+ (* (- v deg) 100.0 1.0e8) 0.5)) 1.0e8))
  (setq mins (AS4R:floor rest) secs (* (- rest mins) 100.0))
  (setq r (* (+ deg (/ mins 60.0) (/ secs 3600.0)) (/ pi 180.0)))
  (if neg (- r) r)
)

;; -----------------------------------------------------------------------
;; result of one conversion
;; *AS4R:RECS*  newest first: (pid x y z code source line), source =
;;              "coords" "polar" or "station"
;; *AS4R:WARNS* newest first: (line text)
;; -----------------------------------------------------------------------

(defun AS4R:reset (fmt)
  (setq *AS4R:FMT* fmt *AS4R:RECS* '() *AS4R:WARNS* '() *AS4R:INFO* '()
        *AS4R:NPTS* 0 *AS4R:NPOLAR* 0 *AS4R:NSTAT* 0 *AS4R:NSKIP* 0 *AS4R:FEET* nil)
)

(defun AS4R:warn (no text) (setq *AS4R:WARNS* (cons (list no text) *AS4R:WARNS*)))
(defun AS4R:skip (no text) (setq *AS4R:NSKIP* (1+ *AS4R:NSKIP*)) (AS4R:warn no text))
(defun AS4R:note (text) (setq *AS4R:INFO* (cons text *AS4R:INFO*)))

(defun AS4R:add (pid x y z code src no)
  (setq *AS4R:RECS* (cons (list pid x y z code src no) *AS4R:RECS*))
  (cond
    ((= src "station") (setq *AS4R:NSTAT* (1+ *AS4R:NSTAT*)))
    (t (setq *AS4R:NPTS* (1+ *AS4R:NPTS*))
       (if (= src "polar") (setq *AS4R:NPOLAR* (1+ *AS4R:NPOLAR*))))
  )
)

;; file -> list of lines (byte order mark removed)
(defun AS4R:read-lines (path / f l out)
  (setq out '())
  (if (setq f (open path "r"))
    (progn
      (while (setq l (read-line f))
        (while (AS4R:starts (substr l (max 1 (strlen l))) "\r") (setq l (substr l 1 (1- (strlen l)))))
        (setq out (cons l out))
      )
      (close f)
      (setq out (reverse out))
      (if (and out (> (strlen (car out)) 2) (= (ascii (car out)) 239))
        (setq out (cons (substr (car out) 4) (cdr out)))
      )
      out
    )
  )
)

;; -----------------------------------------------------------------------
;; Leica GSI
;; -----------------------------------------------------------------------

;; "81..00+0000000012345678" -> ("81" "..00" "+" "0000000012345678") or nil
(defun AS4R:parse-word (tok)
  (if (= (substr tok 1 1) "*") (setq tok (substr tok 2)))
  (if (and (>= (strlen tok) 8) (AS4R:all-digits (substr tok 1 2))
           (member (substr tok 7 1) (list "+" "-")))
    (list (substr tok 1 2) (substr tok 3 4) (substr tok 7 1) (substr tok 8))
  )
)

(defun AS4R:parse-line (line / out w)
  (setq out '())
  (foreach tok (AS4R:words line)
    (if (and (setq w (AS4R:parse-word tok)) (not (assoc (car w) out))) (setq out (cons w out)))
  )
  (reverse out)
)

(defun AS4R:w (words wi) (cdr (assoc wi words)))

(defun AS4R:unpad (s)
  (while (and (> (strlen s) 0) (= (substr s 1 1) "0")) (setq s (substr s 2)))
  s
)

(defun AS4R:wtext (words wi / w) (if (setq w (AS4R:w words wi)) (AS4R:unpad (nth 2 w)) ""))

;; length value of a word or nil (unit = 4th character of the info part)
(defun AS4R:len (w / u div v)
  (setq u (substr (car w) 4 1))
  (setq div (cond ((member u (list "0" "1")) 1000.0) ((member u (list "6" "7")) 10000.0)
                  ((= u "8") 100000.0)))
  (if (and div (AS4R:all-digits (nth 2 w)))
    (progn
      (if (member u (list "1" "7")) (setq *AS4R:FEET* T))
      (setq v (/ (atof (nth 2 w)) div))
      (if (= (nth 1 w) "-") (- v) v)
    )
  )
)

;; angle of a word in radians or nil: 2 gon, 3 degrees, 4 DDDMMSSs, 5 mil
(defun AS4R:ang (w / u d r n)
  (setq u (substr (car w) 4 1) d (nth 2 w) r nil)
  (if (AS4R:all-digits d)
    (progn
      (cond
        ((= u "2") (setq r (AS4R:gon (/ (atof d) 100000.0))))
        ((= u "3") (setq r (* (/ (atof d) 100000.0) (/ pi 180.0))))
        ((= u "4")
          (while (< (strlen d) 8) (setq d (strcat "0" d)))
          (setq n (strlen d))
          (setq r (* (+ (atof (substr d 1 (- n 5))) (/ (atof (substr d (- n 4) 2)) 60.0)
                        (/ (/ (atof (substr d (- n 2) 3)) 10.0) 3600.0))
                     (/ pi 180.0))))
        ((= u "5") (setq r (AS4R:mil (/ (atof d) 1000.0))))
      )
      (if (and r (= (nth 1 w) "-")) (- r) r)
    )
  )
)

(defun AS4R:gsi-meas-p (words)
  (and (AS4R:w words "11")
       (or (and (AS4R:w words "81") (AS4R:w words "82"))
           (and (AS4R:w words "21") (or (AS4R:w words "31") (AS4R:w words "32")))))
)

;; Detect: code lines (41) are tried as belonging to the next measurement
;; (Before), the previous one (After) or all following ones (Sticky). The
;; mode under which the ArchSurv features (digits before the letter) get the fewest
;; different codes wins; ties go to Before, then After.
(defun AS4R:code-events (lines / words ev pid)
  (setq ev '())
  (foreach line lines
    (setq words (AS4R:parse-line (AS4R:trim line)))
    (cond
      ((and (AS4R:w words "41") (not (AS4R:w words "11")))
        (setq ev (cons (list "C" (AS4R:wtext words "41")) ev)))
      ((AS4R:gsi-meas-p words)
        (setq pid (AS4R:wtext words "11"))
        (if (= pid "") (setq pid "0"))
        (if (not *AS4R:NOPAD*) (setq pid (AS4R:restore-id pid)))
        (setq ev (cons (list "M" pid (AS4R:wtext words "71")) ev)))
    )
  )
  (reverse ev)
)

(defun AS4R:simulate (events mode / out pending sticky code)
  (setq out '() pending "" sticky "")
  (foreach ev events
    (if (= (car ev) "C")
      (cond
        ((= mode "Before") (setq pending (nth 1 ev)))
        ((= mode "Sticky") (setq sticky (nth 1 ev)))
        ((and (= mode "After") out (= (nth 1 (car out)) ""))
          (setq out (cons (list (car (car out)) (nth 1 ev)) (cdr out))))
      )
      (progn
        (setq code (nth 2 ev))
        (if (= code "") (setq code (cond ((= mode "Before") pending) ((= mode "Sticky") sticky) (t ""))))
        (if (= mode "Before") (setq pending ""))
        (setq out (cons (list (nth 1 ev) code) out))
      )
    )
  )
  out
)

(defun AS4R:mixed-codes (pairs / keys feats pid k)
  (setq keys '() feats '())
  (foreach p pairs
    (setq pid (car p))
    (if (AS4R:as4-full-p pid)
      (progn
        (setq k (strcat (AS4R:feature pid) "|" (nth 1 p)))
        (if (not (member k keys)) (setq keys (cons k keys)))
        (if (not (member (AS4R:feature pid) feats)) (setq feats (cons (AS4R:feature pid) feats)))
      )
    )
  )
  (- (length keys) (length feats))
)

(defun AS4R:detect-codemode (lines / ev nc nown sb sa ss best)
  (setq ev (AS4R:code-events lines) nc 0 nown 0)
  (foreach e ev
    (if (= (car e) "C") (setq nc (1+ nc)))
    (if (and (= (car e) "M") (/= (nth 2 e) "")) (setq nown (1+ nown)))
  )
  (if (= nc 0)
    (progn
      (AS4R:note (if (> nown 0) "codes: in the measurement line itself (word 71)" "codes: none in this file"))
      "Before"
    )
    (progn
      (setq sb (AS4R:mixed-codes (AS4R:simulate ev "Before"))
            sa (AS4R:mixed-codes (AS4R:simulate ev "After"))
            ss (AS4R:mixed-codes (AS4R:simulate ev "Sticky")))
      (setq best (cond ((and (<= sb sa) (<= sb ss)) "Before") ((<= sa ss) "After") (t "Sticky")))
      (AS4R:note
        (if (and (= sb sa) (= sb ss))
          "codes: position of the code lines (41) cannot be decided from the IDs - Before used; check and choose by hand if needed"
          (strcat "codes: code lines (41) detected as " best " (features with mixed codes: Before "
                  (itoa sb) ", After " (itoa sa) ", Sticky " (itoa ss) ")")))
      best
    )
  )
)

;; gives the newest point without a code the code of a code line (After)
(defun AS4R:code-after (code / done out)
  (setq done nil out '())
  (foreach r *AS4R:RECS*
    (if (and (not done) (/= (nth 5 r) "station"))
      (progn
        (if (= (nth 4 r) "")
          (setq r (list (nth 0 r) (nth 1 r) (nth 2 r) (nth 3 r) code (nth 5 r) (nth 6 r))))
        (setq done T)
      )
    )
    (setq out (cons r out))
  )
  (setq *AS4R:RECS* (reverse out))
)

;; some instruments write several GSI blocks into one line; a block starts
;; with word 11 or 41 -> list of (line-number block-text)
(defun AS4R:split-blocks (lines / out no cur w)
  (setq out '() no 0)
  (foreach line lines
    (setq no (1+ no) cur "")
    (foreach tok (AS4R:words line)
      (setq w (AS4R:parse-word tok))
      (if (and (/= cur "") w (member (car w) (list "11" "41")))
        (setq out (cons (list no cur) out) cur ""))
      (setq cur (if (= cur "") tok (strcat cur " " tok)))
    )
    (setq out (cons (list no cur) out))
  )
  (reverse out)
)

;; Lines without coordinates in a file that has 81-83 elsewhere are setup
;; measurements whose Hz is not oriented yet - they are not computed.
(defun AS4R:read-gsi (lines mode / line blocks no words data11 rawpid pid trunc own code
                       isstation tmp ste stn sth hi hr x y z src hz v sd hd dz
                       pending sticky polarok)
  (AS4R:reset "Leica GSI")
  (setq polarok T)
  (foreach line lines
    (foreach tok (AS4R:words line)
      (if (= (substr tok 1 1) "*") (setq tok (substr tok 2)))
      (if (= (substr tok 1 2) "81") (setq polarok nil))
    )
  )
  (setq blocks (AS4R:split-blocks lines))
  (if (= mode "Detect")
    (setq mode (AS4R:detect-codemode (mapcar 'cadr blocks)))
    (AS4R:note (strcat "codes: code lines (41) assigned as " mode " (set by user)"))
  )
  (setq pending "" sticky "" ste nil stn nil sth nil hi 0.0 hr 0.0)
  (foreach b blocks
    (setq no (car b) line (AS4R:trim (cadr b)))
    (if (> (strlen line) 0)
      (progn
        (setq words (AS4R:parse-line line))
        (cond
          ((not words) (AS4R:skip no (strcat "not a GSI line, skipped: " (substr line 1 40))))
          ((and (AS4R:w words "41") (not (AS4R:w words "11")))
            (setq code (AS4R:wtext words "41"))
            (cond
              ((= mode "Before") (setq pending code))
              ((= mode "Sticky") (setq sticky code))
              ((= mode "After") (AS4R:code-after code))
            )
          )
          ((not (AS4R:w words "11")) (AS4R:skip no "no point ID (word 11), skipped"))
          (t
            (setq data11 (nth 2 (AS4R:w words "11")))
            (setq rawpid (AS4R:unpad data11))
            (if (= rawpid "") (setq rawpid "0"))
            (setq pid (if *AS4R:NOPAD* rawpid (AS4R:restore-id rawpid)))
            (setq trunc (and (= (strlen data11) 8) (/= (substr data11 1 1) "0")))
            (setq isstation nil)
            (if (and (AS4R:w words "84") (AS4R:w words "85"))
              (setq ste (AS4R:len (AS4R:w words "84")) stn (AS4R:len (AS4R:w words "85")) isstation T))
            (if (AS4R:w words "86") (setq sth (AS4R:len (AS4R:w words "86")) isstation T))
            (if (and (AS4R:w words "88") (setq tmp (AS4R:len (AS4R:w words "88")))) (setq hi tmp))
            (if (and (AS4R:w words "87") (setq tmp (AS4R:len (AS4R:w words "87")))) (setq hr tmp))
            (setq own (AS4R:wtext words "71"))
            (setq x nil y nil z nil src nil)
            (cond
              ((and (AS4R:w words "81") (AS4R:w words "82"))
                (setq x (AS4R:len (AS4R:w words "81")) y (AS4R:len (AS4R:w words "82")) src "coords")
                (if (AS4R:w words "83")
                  (setq z (AS4R:len (AS4R:w words "83")))
                  (progn (setq z 0.0) (AS4R:warn no (strcat "no elevation (word 83) for " pid ", z = 0")))
                )
              )
              ((and (AS4R:w words "21") (AS4R:w words "22") (or (AS4R:w words "31") (AS4R:w words "32")))
                (cond
                  ((not polarok)
                    (AS4R:skip no (strcat pid " has no coordinates (setup/control measurement in a file with 81-83), skipped")))
                  (t
                    (if (not (and ste stn))
                      (progn
                        (setq ste 0.0 stn 0.0 sth (if sth sth 0.0))
                        (AS4R:note "WARNING: no station in the file - points computed from a station at 0/0/0 (local coordinates)")))
                    (setq hz (AS4R:ang (AS4R:w words "21")) v (AS4R:ang (AS4R:w words "22")) hd nil dz nil)
                    (if (AS4R:w words "31")
                      (if (and (setq sd (AS4R:len (AS4R:w words "31"))) v)
                        (setq hd (* sd (sin v)) dz (* sd (cos v))))
                      (if (and (setq hd (AS4R:len (AS4R:w words "32"))) v)
                        (setq dz (if (> (abs (sin v)) 1.0e-12) (/ (* hd (cos v)) (sin v)) 0.0)))
                    )
                    (if (and hz hd dz)
                      (progn
                        (setq x (+ ste (* hd (sin hz))) y (+ stn (* hd (cos hz)))
                              z (- (+ (if sth sth 0.0) hi dz) hr))
                        (if (not sth)
                          (progn (setq sth 0.0)
                                 (AS4R:note "WARNING: station height unknown - heights relative to 0")))
                      )
                    )
                    (setq src "polar")
                  )
                )
              )
              (isstation
                (if (and ste stn)
                  (AS4R:add rawpid ste stn (if sth sth 0.0) (if (= own "") "station" own) "station" no)))
              (t (AS4R:skip no (strcat pid " has no coordinates (81/82) and no polar data, skipped")))
            )
            (if src
              (if (and x y z)
                (progn
                  (if trunc
                    (AS4R:warn no (strcat "point ID '" rawpid "' uses all 8 GSI8 characters - may be cut off, written as '"
                                          pid "' (ArchSurv IDs need GSI16)")))
                  (setq code (cond ((/= own "") own)
                                   ((and (= mode "Before") (/= pending "")) pending)
                                   ((= mode "Sticky") sticky)
                                   (t "")))
                  (if (= mode "Before") (setq pending ""))
                  (AS4R:add pid x y z code src no)
                )
                (AS4R:skip no (strcat "could not read a value of " pid ", skipped"))
              )
            )
          )
        )
      )
    )
  )
)

;; -----------------------------------------------------------------------
;; Leica IDX: POINTS table. CLASS MEAS = measurements; CLASS FIX = known
;; points and stations - per ID only the last FIX row counts, and FIX points
;; that were measured are not written twice. Sub-tables are skipped.
;; -----------------------------------------------------------------------

(defun AS4R:col (cols fields name / i r)
  (setq i 0 r "")
  (foreach c cols (if (and (= c name) (< i (length fields))) (setq r (nth i fields))) (setq i (1+ i)))
  r
)

(defun AS4R:read-idx (lines / no cols sub up t1 f pid e n z row meas fix measured rows)
  (AS4R:reset "Leica IDX")
  (setq no 0 cols nil sub nil meas '() fix '())
  (foreach line lines
    (setq no (1+ no) t1 (AS4R:trim line) up (strcase t1))
    (cond
      ((= t1 "") nil)
      ((not cols)
        (if (and (AS4R:starts up "POINTS") (AS4R:find t1 "("))
          (setq cols (mapcar 'AS4R:trim
                       (AS4R:split (strcase (substr t1 (1+ (AS4R:find t1 "("))
                                                   (- (AS4R:rfind t1 ")") (AS4R:find t1 "(") 1))) ",")))))
      ((AS4R:starts up "END POINTS") (setq cols nil))
      ((not (AS4R:digit-p (substr t1 1 1))) (setq sub (not (AS4R:starts up "END "))))
      (sub nil)
      (t
        (while (= (substr t1 (strlen t1) 1) ";") (setq t1 (substr t1 1 (1- (strlen t1)))))
        (setq f (mapcar 'AS4R:unquote (AS4R:split t1 ",")))
        (setq pid (AS4R:col cols f "POINTID")
              e (AS4R:num (AS4R:col cols f "EAST")) n (AS4R:num (AS4R:col cols f "NORTH"))
              z (AS4R:num (AS4R:col cols f "ELEVATION")))
        (if (and e n)
          (progn
            (setq row (list pid e n (if z z 0.0) (AS4R:col cols f "CODE") no))
            (if (= (strcase (AS4R:col cols f "CLASS")) "FIX")
              (setq fix (cons row (AS4R:drop-id fix pid)))
              (setq meas (cons row meas)))
          )
          (AS4R:skip no (strcat (if (= pid "") "?" pid) " has no coordinates in the IDX, skipped"))
        )
      )
    )
  )
  (setq measured (mapcar 'car meas) rows '())
  (foreach r fix
    (if (not (member (car r) measured))
      (setq rows (cons (list (nth 0 r) (nth 1 r) (nth 2 r) (nth 3 r)
                             (if (= (nth 4 r) "") "station" (nth 4 r)) (nth 5 r) "station") rows))))
  (setq rows (AS4R:merge (mapcar '(lambda (r) (append r (list "coords"))) (reverse meas))
                         (AS4R:sort-by-line rows) 5))
  (foreach r rows
    (AS4R:add (nth 0 r) (nth 1 r) (nth 2 r) (nth 3 r) (nth 4 r) (nth 6 r) (nth 5 r)))
  (if (and (not rows) (not *AS4R:WARNS*)) (AS4R:note "no POINTS table found"))
  (setq measured nil)
)

(defun AS4R:drop-id (rows pid / out)
  (setq out '())
  (foreach r rows (if (/= (car r) pid) (setq out (cons r out))))
  (reverse out)
)

;; rows (... line at position 5 ...) sorted by line number (insertion sort)
(defun AS4R:sort-by-line (rows / out done head)
  (setq out '())
  (foreach r rows
    (setq head '() done nil)
    (while (and out (not done))
      (if (< (nth 5 (car out)) (nth 5 r))
        (setq head (cons (car out) head) out (cdr out))
        (setq done T)
      )
    )
    (setq out (append (reverse head) (list r) out))
  )
  out
)

;; -----------------------------------------------------------------------
;; Sokkia SDR33: fields of 16 characters after the 4-character record type.
;; 00 header (col 41 angle unit 1 deg / 2 gon / 4 mil, col 45 1 NEZ / 2 ENZ),
;; 01 instrument (col 51 vertical zero 1 zenith / 2 horizon), 02 station
;; (id N E H hi desc), 03 target height, 07 backsight (stn bs azimuth circle),
;; 08 coordinates (id N E H code), 09 observation (stn pt sd va ha code).
;; -----------------------------------------------------------------------

(defun AS4R:sdr-f (raw i) (AS4R:trim (substr raw (+ 5 (* 16 i)) 16)))

(defun AS4R:sdr-ang (v unit) (cond ((= unit "2") (AS4R:gon v)) ((= unit "4") (AS4R:mil v))))

(defun AS4R:read-sdr (lines / no raw rt enz unit vazen station orient bspt ht nobs
                       pid a1 a2 e n z hi stn pt sd va ha v az hd bsaz circ)
  (AS4R:reset "Sokkia SDR33")
  (setq no 0 enz nil unit "1" vazen T station nil orient nil bspt nil ht 0.0 nobs 0)
  (foreach raw lines
    (setq no (1+ no) rt (substr raw 1 2))
    (cond
      ((= (AS4R:trim raw) "") nil)
      ((= rt "00") (setq unit (substr raw 41 1) enz (= (substr raw 45 1) "2"))
                   (if (= unit "") (setq unit "1")))
      ((= rt "01") (setq vazen (/= (substr raw 51 1) "2")))
      ((= rt "03") (setq ht (AS4R:num0 (AS4R:sdr-f raw 0))))
      ((not (member rt (list "02" "07" "08" "09"))) nil)
      ((and (member rt (list "02" "08")) (< (strlen (AS4R:rtrim-only raw)) 52))
        (AS4R:skip no "short record - looks like SDR2x (4-digit point IDs); set the instrument to SDR33 output, skipped"))
      ((member rt (list "02" "08"))
        (setq pid (AS4R:sdr-f raw 0) a1 (AS4R:num (AS4R:sdr-f raw 1)) a2 (AS4R:num (AS4R:sdr-f raw 2))
              z (AS4R:num (AS4R:sdr-f raw 3)))
        (if enz (setq n a2 e a1) (setq n a1 e a2))
        (if (not z) (setq z 0.0))
        (cond
          ((not (and n e)) (AS4R:skip no (strcat pid ": coordinates not readable, skipped")))
          ((= rt "08") (AS4R:add pid e n z (AS4R:sdr-f raw 4) "coords" no))
          (t (setq hi (AS4R:num0 (AS4R:sdr-f raw 4)))
             (setq station (list pid e n z hi) orient nil bspt nil)
             (AS4R:add pid e n z (if (= (AS4R:sdr-f raw 5) "") "station" (AS4R:sdr-f raw 5)) "station" no))
        )
      )
      ((not (member unit (list "2" "4"))) (if (= rt "09") (setq nobs (1+ nobs))))
      ((= rt "07")
        (setq bspt (AS4R:sdr-f raw 1) bsaz (AS4R:num (AS4R:sdr-f raw 2)) circ (AS4R:num (AS4R:sdr-f raw 3)))
        (if (and bsaz circ) (setq orient (- (AS4R:sdr-ang bsaz unit) (AS4R:sdr-ang circ unit)))))
      (t
        (setq stn (AS4R:sdr-f raw 0) pt (AS4R:sdr-f raw 1))
        (setq sd (AS4R:num (AS4R:sdr-f raw 2)) va (AS4R:num (AS4R:sdr-f raw 3)) ha (AS4R:num (AS4R:sdr-f raw 4)))
        (cond
          ((or (not station) (/= (car station) stn))
            (AS4R:skip no (strcat pt ": observation from station " stn " without station record, skipped")))
          ((= pt bspt) (AS4R:skip no (strcat pt ": backsight observation, not written as a point")))
          ((not (and sd va ha)) (AS4R:skip no (strcat pt ": incomplete observation, skipped")))
          (t
            (setq v (AS4R:sdr-ang va unit))
            (if (not vazen) (setq v (- (/ pi 2.0) v)))
            (setq az (+ (AS4R:sdr-ang ha unit) (if orient orient 0.0)) hd (* sd (sin v)))
            (AS4R:add pt (+ (nth 1 station) (* hd (sin az))) (+ (nth 2 station) (* hd (cos az)))
                      (- (+ (nth 3 station) (nth 4 station) (* sd (cos v))) ht)
                      (AS4R:sdr-f raw 5) "polar" no))
        )
      )
    )
  )
  (if (> nobs 0)
    (AS4R:note (strcat (itoa nobs) " observation(s) (09) in degrees not computed - set the angle unit to gon or export coordinates (08 records)")))
  (AS4R:note (strcat "coordinate order " (if enz "ENZ" "NEZ")))
)

(defun AS4R:rtrim-only (s)
  (while (and (> (strlen s) 0) (AS4R:ws-p (substr s (strlen s) 1))) (setq s (substr s 1 (1- (strlen s)))))
  s
)

;; -----------------------------------------------------------------------
;; Nikon RAW V2.00
;; -----------------------------------------------------------------------

(defun AS4R:nik-ang (v gons) (if gons (AS4R:gon v) (AS4R:dms v)))

(defun AS4R:pad (l n) (while (< (length l) n) (setq l (append l (list "")))) l)

(defun AS4R:read-nikon (lines / no t1 f rt txt order gons haaz vazen known st stn hi bsaz bsha
                         vals c pt g ht sd ha va az v hd off p)
  (AS4R:reset "Nikon RAW")
  (setq no 0 order "NEZ" gons nil haaz nil vazen T known '() st nil)
  (foreach line lines
    (setq no (1+ no) t1 (AS4R:trim line))
    (if (/= t1 "")
      (progn
        (setq f (mapcar 'AS4R:trim (AS4R:split t1 ",")) rt (strcase (car f)))
        (cond
          ((= rt "CO")
            (setq txt (strcase (AS4R:join (cdr f) ",") T))
            (cond
              ((AS4R:starts txt "coord order:")
                (setq order (strcase (AS4R:trim (substr txt 13))))
                (if (= order "") (setq order "NEZ"))
                (if (member order (list "XYZ" "YXZ"))
                  (progn
                    (AS4R:note (strcat "coordinate label " order " read as " (if (= order "XYZ") "NEZ" "ENZ") " (X = north)"))
                    (setq order (if (= order "XYZ") "NEZ" "ENZ")))))
              ((AS4R:starts txt "angle units:") (setq gons (or (AS4R:find txt "gon") (AS4R:find txt "grad"))))
              ((AS4R:starts txt "ha raw data:") (setq haaz (AS4R:find txt "azimuth")))
              ((AS4R:starts txt "zero va:") (setq vazen (AS4R:find txt "zenith")))
            )
          )
          ((member rt (list "UP" "MP" "CC" "RE"))
            (setq vals (if (>= (length f) 6) (mapcar 'AS4R:num (list (nth 3 f) (nth 4 f) (nth 5 f))) (list nil)))
            (if (member nil vals)
              (AS4R:skip no (strcat rt " record without readable coordinates, skipped"))
              (progn
                (setq c (AS4R:by-order order vals) pt (nth 1 f))
                (setq known (cons (list pt c) known))
                (AS4R:add pt (nth 0 c) (nth 1 c) (nth 2 c) (if (> (length f) 6) (nth 6 f) "") "coords" no)
              )
            )
          )
          ((= rt "ST")
            (setq stn (if (> (length f) 1) (nth 1 f) "")
                  hi (if (> (length f) 5) (AS4R:num0 (nth 5 f)) 0.0)
                  bsaz (if (> (length f) 6) (AS4R:num (nth 6 f)))
                  bsha (if (> (length f) 7) (AS4R:num (nth 7 f))))
            (if (not (assoc stn known))
              (progn   ;; the instrument itself records a new station as 0/0/0
                (setq known (cons (list stn (list 0.0 0.0 0.0)) known))
                (AS4R:note (strcat "WARNING: station " stn " has no coordinates - set to 0/0/0 like the instrument does (local coordinates)"))))
            (if (setq p (cadr (assoc stn known)))
              (progn
                (setq off (if (and (not haaz) bsaz bsha) (- (AS4R:nik-ang bsaz gons) (AS4R:nik-ang bsha gons)) 0.0))
                (setq st (list (nth 0 p) (nth 1 p) (nth 2 p) hi off))
                (AS4R:add stn (nth 0 p) (nth 1 p) (nth 2 p) "station" "station" no)
              )
              (progn (setq st nil)
                     (AS4R:skip no (strcat "station " stn " has no known coordinates - its shots are skipped")))
            )
          )
          ((= rt "F1") (AS4R:skip no "F1 (station setup shot) not written as a point"))
          ((member rt (list "SS" "CP"))
            (setq g (AS4R:pad (if (= rt "SS") f (cons (nth 0 f) (cons (nth 1 f) (cdr (cdr (cdr f)))))) 8))
            ;; the time can be missing: SS,pt,ht,sd,ha,va,code
            (if (and (= (nth 7 g) "") (not (AS4R:find (nth 6 g) ":")))
              (setq g (list (nth 0 g) (nth 1 g) (nth 2 g) (nth 3 g) (nth 4 g) (nth 5 g) "" (nth 6 g))))
            (setq pt (if (= (nth 1 g) "") "?" (nth 1 g))
                  ht (AS4R:num (nth 2 g)) sd (AS4R:num (nth 3 g)) ha (AS4R:num (nth 4 g)) va (AS4R:num (nth 5 g)))
            (if (or (not st) (not sd) (not ha) (not va))
              (AS4R:skip no (strcat rt " " pt ": no station or incomplete values, skipped"))
              (progn
                (setq az (+ (AS4R:nik-ang ha gons) (nth 4 st)) v (AS4R:nik-ang va gons))
                (if (not vazen) (setq v (- (/ pi 2.0) v)))
                (setq hd (* sd (sin v)))
                (setq p (list (+ (nth 0 st) (* hd (sin az))) (+ (nth 1 st) (* hd (cos az)))
                              (- (+ (nth 2 st) (nth 3 st) (* sd (cos v))) (if ht ht 0.0))))
                (setq known (cons (list pt p) known))
                (AS4R:add pt (nth 0 p) (nth 1 p) (nth 2 p) (nth 7 g) "polar" no)
              )
            )
          )
        )
      )
    )
  )
  (AS4R:note (strcat "angles read as " (if gons "gon" "DDD.MMSS") ", coordinate order " order))
)

(defun AS4R:join (l d / s)
  (setq s (car l))
  (foreach x (cdr l) (setq s (strcat s d x)))
  (if s s "")
)

;; three values in the given order (e.g. "NEZ") -> (e n z)
(defun AS4R:by-order (order vals / e n z i c)
  (setq i 0 e nil n nil z 0.0)
  (while (< i 3)
    (setq c (substr order (1+ i) 1))
    (cond ((= c "E") (setq e (nth i vals))) ((= c "N") (setq n (nth i vals))) ((= c "Z") (setq z (nth i vals))))
    (setq i (1+ i))
  )
  (list e n z)
)

;; -----------------------------------------------------------------------
;; Carlson RW5 (TDS raw data): comma-separated, fields marked by a prefix
;; -----------------------------------------------------------------------

(setq *AS4R:RW5KEYS* (list "--" "OP" "FP" "BP" "BS" "BC" "AR" "AZ" "ZE" "SD" "HD" "HI" "HR"
                           "PN" "EL" "UN" "AU" "N" "E"))

(defun AS4R:rw5-fields (parts / d k p up found)
  (setq d '())
  (foreach p parts
    (setq p (AS4R:trim p) up (strcase p) found nil)
    (foreach k *AS4R:RW5KEYS*
      (if (and (not found) (AS4R:starts up k))
        (setq found T d (cons (list k (AS4R:trim (substr p (1+ (strlen k))))) (AS4R:drop-id d k)))))
  )
  d
)

(defun AS4R:fld (d k) (cadr (assoc k d)))

(defun AS4R:read-rw5 (lines / no t1 parts rt d gons known occ hi hr bsaz bc sets pt n e z bp
                       az ze sd hd v hd2 dz s p)
  (AS4R:reset "Carlson RW5")
  (setq no 0 gons nil known '() occ nil hi 0.0 hr 0.0 bsaz 0.0 bc 0.0 sets 0)
  (foreach line lines
    (setq no (1+ no) t1 (AS4R:trim line))
    (if (/= t1 "")
      (progn
        (setq parts (AS4R:split t1 ",") rt (strcase (AS4R:trim (car parts))) d (AS4R:rw5-fields (cdr parts)))
        (cond
          ((= rt "MO")
            (setq gons (= (AS4R:fld d "AU") "1"))
            (if (member (if (AS4R:fld d "UN") (AS4R:fld d "UN") "1") (list "0" "2"))
              (AS4R:note "distances in feet - written unchanged")))
          ((member rt (list "OC" "SP"))
            (setq pt (AS4R:or-str (AS4R:fld d "OP") (AS4R:or-str (AS4R:fld d "PN") "?")))
            (setq n (AS4R:num (if (AS4R:fld d "N") (AS4R:fld d "N") ""))
                  e (AS4R:num (if (AS4R:fld d "E") (AS4R:fld d "E") ""))
                  z (AS4R:num (if (AS4R:fld d "EL") (AS4R:fld d "EL") "0")))
            (if (not z) (setq z 0.0))
            (if (not (and n e))
              (AS4R:skip no (strcat rt " " pt " without coordinates, skipped"))
              (progn
                (setq known (cons (list pt (list e n z)) known))
                (if (= rt "OC")
                  (progn (setq occ (list e n z))
                         (AS4R:add pt e n z (AS4R:or-str (AS4R:fld d "--") "station") "station" no))
                  (AS4R:add pt e n z (AS4R:or-str (AS4R:fld d "--") "") "coords" no))
              )
            )
          )
          ((= rt "LS")
            (if (AS4R:fld d "HI") (setq hi (AS4R:num0 (AS4R:fld d "HI"))))
            (if (AS4R:fld d "HR") (setq hr (AS4R:num0 (AS4R:fld d "HR")))))
          ((= rt "BK")
            (if (setq p (cadr (assoc (AS4R:fld d "OP") known))) (setq occ p))
            (setq bp (cadr (assoc (AS4R:or-str (AS4R:fld d "BP") "") known)))
            (if (and occ bp (not (and (= (nth 0 bp) (nth 0 occ)) (= (nth 1 bp) (nth 1 occ)))))
              (setq bsaz (atan (- (nth 0 bp) (nth 0 occ)) (- (nth 1 bp) (nth 1 occ))))
              (setq bsaz (AS4R:nik-ang (AS4R:num0 (AS4R:or-str (AS4R:fld d "BS") "0")) gons)))
            (setq bc (AS4R:nik-ang (AS4R:num0 (AS4R:or-str (AS4R:fld d "BC") "0")) gons)))
          ((member rt (list "SS" "TR"))
            (setq pt (AS4R:or-str (AS4R:fld d "FP") "?"))
            (if (setq p (cadr (assoc (AS4R:fld d "OP") known))) (setq occ p))
            (cond
              ((not occ) (AS4R:skip no (strcat rt " " pt ": no occupied point with coordinates, skipped")))
              ((and (not (AS4R:fld d "AZ")) (not (AS4R:fld d "AR")))
                (AS4R:skip no (strcat rt " " pt ": no AZ/AR angle, skipped")))
              (t
                (setq az (if (AS4R:fld d "AZ")
                           (AS4R:nik-ang (AS4R:num0 (AS4R:fld d "AZ")) gons)
                           (- (+ bsaz (AS4R:nik-ang (AS4R:num0 (AS4R:fld d "AR")) gons)) bc)))
                (setq ze (AS4R:num (AS4R:or-str (AS4R:fld d "ZE") ""))
                      sd (AS4R:num (AS4R:or-str (AS4R:fld d "SD") ""))
                      hd (AS4R:num (AS4R:or-str (AS4R:fld d "HD") "")))
                (if (or (not ze) (and (not sd) (not hd)))
                  (AS4R:skip no (strcat rt " " pt ": zenith or distance missing, skipped"))
                  (progn
                    (setq v (AS4R:nik-ang ze gons))
                    (if sd
                      (setq hd2 (* sd (sin v)) dz (* sd (cos v)))
                      (setq s (sin v) hd2 hd dz (if (> (abs s) 1.0e-12) (/ (* hd (cos v)) s) 0.0)))
                    (setq p (list (+ (nth 0 occ) (* hd2 (sin az))) (+ (nth 1 occ) (* hd2 (cos az)))
                                  (- (+ (nth 2 occ) hi dz) hr)))
                    (setq known (cons (list pt p) known))
                    (AS4R:add pt (nth 0 p) (nth 1 p) (nth 2 p) (AS4R:or-str (AS4R:fld d "--") "") "polar" no)
                  )
                )
              )
            )
          )
          ((member rt (list "BD" "BR" "FD" "FR")) (setq sets (1+ sets)))
        )
      )
    )
  )
  (if (> sets 0) (AS4R:note (strcat (itoa sets) " angle-set record(s) (BD/BR/FD/FR) not used")))
  (AS4R:note (strcat "angles read as " (if gons "gon" "DDD.MMSS")))
)

(defun AS4R:or-str (a b) (if (and a (/= a "")) a b))

;; -----------------------------------------------------------------------
;; delimited text: delimiter tab ; | , or blanks; header row by name,
;; otherwise PENZD or PNEZD (*AS4R:ORDER*)
;; -----------------------------------------------------------------------

(setq *AS4R:HEAD*
  (list (list "pid" (list "point_id" "pointid" "point id" "point" "pt" "pnt" "name" "punkt"
                          "punktnummer" "pnr" "id" "number" "nr"))
        (list "e" (list "e" "east" "easting" "ost" "rechtswert" "rw" "x" "lon" "long" "longitude" "lng" "laenge"))
        (list "n" (list "n" "north" "northing" "nord" "hochwert" "hw" "y" "lat" "latitude" "breite"))
        (list "z" (list "z" "h" "elev" "elevation" "height" "hoehe" "alt"))
        (list "code" (list "code" "desc" "description" "beschreibung" "attribut" "attribute" "label" "remark"))))

(defun AS4R:split-text (line / d parts res)
  (setq res nil)
  (foreach d (list "\t" ";" "|" ",")
    (if (not res)
      (progn
        (setq parts (mapcar 'AS4R:unquote (AS4R:split line d)))
        (if (= d "\t") (setq parts (AS4R:drop-id-str parts "")))
        (if (> (length parts) 1) (setq res parts))
      )
    )
  )
  (if res res (AS4R:words line))
)

(defun AS4R:drop-id-str (l x / out)
  (setq out '())
  (foreach v l (if (/= v x) (setq out (cons v out))))
  (reverse out)
)

(defun AS4R:get (parts use role / i)
  (if (and (setq i (cadr (assoc role use))) (< i (length parts))) (nth i parts) "")
)

(defun AS4R:read-text (lines / no t1 parts idx other low m i nonnum use e n z zs)
  (AS4R:reset "delimited text")
  (setq no 0 idx nil other 0)
  (foreach line lines
    (setq no (1+ no) t1 (AS4R:trim line))
    (if (/= t1 "")
      (progn
        (setq parts (AS4R:split-text t1) use nil)
        (setq nonnum 0)
        (foreach p parts (if (not (AS4R:num p)) (setq nonnum (1+ nonnum))))
        (if (and (not idx) (>= (length parts) 3) (>= nonnum 3))
          (progn
            (setq low (mapcar '(lambda (p) (strcase p T)) parts) m '())
            (foreach role *AS4R:HEAD*
              (setq i 0)
              (foreach h low
                (if (and (not (assoc (car role) m)) (member h (cadr role)) (not (AS4R:used-p m i)))
                  (setq m (cons (list (car role) i) m)))
                (setq i (1+ i))
              )
            )
            (if (and (assoc "e" m) (assoc "n" m))
              (progn
                (setq idx m use T)
                (AS4R:note "columns taken from the header row")
                (if (= (nth (cadr (assoc "e" m)) low) "x")
                  (AS4R:note "header X/Y read as X = easting, Y = northing (GIS convention)"))
              )
            )
          )
        )
        (if (not use)
          (progn
            (setq use (if idx idx
                        (if (= *AS4R:ORDER* "PNEZD")
                          (list (list "pid" 0) (list "n" 1) (list "e" 2) (list "z" 3) (list "code" 4))
                          (list (list "pid" 0) (list "e" 1) (list "n" 2) (list "z" 3) (list "code" 4)))))
            (if (< (length parts) 3)
              (setq other (1+ other))
              (progn
                (setq e (AS4R:num (AS4R:get parts use "e")) n (AS4R:num (AS4R:get parts use "n"))
                      zs (AS4R:get parts use "z") z (if (/= zs "") (AS4R:num zs) 0.0))
                (if (and e n)
                  (AS4R:add (AS4R:get parts use "pid") e n (if z z 0.0) (AS4R:get parts use "code") "coords" no)
                  (setq other (1+ other)))
              )
            )
          )
        )
      )
    )
  )
  (if (> other 0) (AS4R:note (strcat (itoa other) " line(s) without coordinates ignored (headers, titles)")))
  (if (not idx) (AS4R:note (strcat "column order " *AS4R:ORDER* " (P=point, E=east, N=north, Z=height, D=code)")))
)

(defun AS4R:used-p (m i / r) (setq r nil) (foreach x m (if (= (cadr x) i) (setq r T))) r)

;; -----------------------------------------------------------------------
;; format detection, common rules, output
;; -----------------------------------------------------------------------

(defun AS4R:count-if (fn l / n) (setq n 0) (foreach x l (if (apply fn (list x)) (setq n (1+ n)))) n)

(defun AS4R:detect-format (lines path / sample n heads lim)
  (setq sample '())
  (foreach l lines
    (if (and (< (length sample) 60) (/= (AS4R:trim l) "")) (setq sample (cons (AS4R:trim l) sample))))
  (setq sample (reverse sample) n (length sample) lim (* 0.8 n))
  (setq heads (mapcar '(lambda (l) (if (AS4R:starts l "--") "--" (strcase (AS4R:trim (car (AS4R:split l ",")))))) sample))
  (cond
    ((= n 0) "text")
    ((and (member "HEADER" (mapcar 'strcase (AS4R:first-n sample 3)))
          (> (AS4R:count-if '(lambda (l) (AS4R:find (strcase l) "DATABASE")) lines) 0))
      "idx")
    ((>= (AS4R:count-if 'AS4R:gsi-line-p sample) (max 1 lim)) "gsi")
    ((and (>= (AS4R:count-if '(lambda (h) (member h (list "CO" "ST" "SS" "UP" "MP" "CC" "RE" "CP" "F1" "SO"))) heads) lim)
          (or (= (AS4R:ext path) ".raw")
              (> (AS4R:count-if '(lambda (l) (AS4R:starts (strcase l) "CO,")) sample) 0)))
      "nikon")
    ((>= (AS4R:count-if '(lambda (h) (member h (list "MO" "JB" "OC" "BK" "LS" "SS" "SP" "TR" "BD" "BR"
                                                       "FD" "FR" "--" "GPS" "GS"))) heads) lim)
      "rw5")
    ((and (>= (AS4R:count-if 'AS4R:sdr-line-p sample) lim)
          (> (AS4R:count-if '(lambda (l) (member (substr l 1 2) (list "08" "09" "02" "00" "10"))) sample) 0))
      "sdr33")
    (t "text")
  )
)

(defun AS4R:first-n (l n / out)
  (setq out '())
  (while (and l (> n 0)) (setq out (cons (car l) out) l (cdr l) n (1- n)))
  (reverse out)
)

(defun AS4R:gsi-line-p (l / ok)
  (setq ok T)
  (foreach tok (AS4R:words l) (if (not (AS4R:parse-word tok)) (setq ok nil)))
  ok
)

;; ^(0\d|1[0-3])[A-Z][A-Z0-9]
(defun AS4R:sdr-line-p (l / a b c d)
  (setq a (substr l 1 1) b (substr l 2 1) c (substr l 3 1) d (substr l 4 1))
  (and (or (and (= a "0") (AS4R:digit-p b)) (and (= a "1") (member b (list "0" "1" "2" "3"))))
       (and (>= (ascii c) 65) (<= (ascii c) 90) (= (strlen c) 1))
       (or (and (>= (ascii d) 65) (<= (ascii d) 90) (= (strlen d) 1)) (AS4R:digit-p d)))
)

;; merges two lists that are each sorted by the number at position k
(defun AS4R:merge (a b k / out)
  (setq out '())
  (while (or a b)
    (if (and a (or (not b) (<= (nth k (car a)) (nth k (car b)))))
      (setq out (cons (car a) out) a (cdr a))
      (setq out (cons (car b) out) b (cdr b))
    )
  )
  (reverse out)
)

;; rules common to every format: restore ArchSurv IDs, empty codes, drop placeholders
;; (x = y = z, e.g. 0/0/0), optional station rows, only ArchSurv IDs,
;; warning for longitude/latitude
(defun AS4R:finish ( / keep late nfilt st pid why pts geo x0 x1 y0 y1)
  (setq keep '() late '() nfilt 0)
  (foreach r (reverse *AS4R:RECS*)
    (setq st (= (nth 5 r) "station") pid (nth 0 r) why nil)
    (if (and (not *AS4R:NOPAD*) (not st)) (setq pid (AS4R:restore-id pid)))
    (cond
      ((and (= (nth 1 r) (nth 2 r)) (= (nth 2 r) (nth 3 r)))
        (setq why (strcat pid " has the placeholder coordinates " (AS4R:pyfloat (nth 1 r)) "/"
                          (AS4R:pyfloat (nth 2 r)) "/" (AS4R:pyfloat (nth 3 r)) ", skipped"))
        (setq *AS4R:NSKIP* (1+ *AS4R:NSKIP*)))
      ((and st *AS4R:NOSTATIONS*) (setq why ""))
      ((and *AS4R:AS4ONLY* (not st) (not (AS4R:as4-full-p (AS4R:clean pid))))
        (setq why (strcat pid " is not an ArchSurv point ID (such as 0000A00000), left out") nfilt (1+ nfilt)))
      (t (setq keep (cons (list pid (nth 1 r) (nth 2 r) (nth 3 r)
                                (if (AS4R:dashes-p (nth 4 r)) "" (nth 4 r)) (nth 5 r) (nth 6 r))
                          keep)))
    )
    (if why
      (progn
        (if (/= why "") (setq late (cons (list (nth 6 r) why) late)))
        (if st
          (setq *AS4R:NSTAT* (1- *AS4R:NSTAT*))
          (progn (setq *AS4R:NPTS* (1- *AS4R:NPTS*))
                 (if (= (nth 5 r) "polar") (setq *AS4R:NPOLAR* (1- *AS4R:NPOLAR*)))))
      )
    )
  )
  (setq *AS4R:RECS* keep)
  (setq *AS4R:WARNS* (reverse (AS4R:merge (reverse *AS4R:WARNS*) (reverse late) 0)))
  (if *AS4R:AS4ONLY* (AS4R:note (strcat "only ArchSurv IDs: " (itoa nfilt) " point(s) left out")))
  (setq pts 0 geo T)
  (foreach r keep
    (if (/= (nth 5 r) "station")
      (progn
        (if (= pts 0) (setq x0 (nth 1 r) x1 x0 y0 (nth 2 r) y1 y0))
        (setq pts (1+ pts) x0 (min x0 (nth 1 r)) x1 (max x1 (nth 1 r)) y0 (min y0 (nth 2 r)) y1 (max y1 (nth 2 r)))
        (if (or (> (abs (nth 1 r)) 180.0) (> (abs (nth 2 r)) 90.0)) (setq geo nil)))))
  (if (and geo (> pts 0) (or (>= (- x1 x0) 1.0) (>= (- y1 y0) 1.0))) (setq geo nil))
  (if (and (> pts 0) geo)
    (AS4R:note "WARNING: all coordinates look like longitude/latitude in degrees. ArchSurv needs projected coordinates in metres (e.g. EPSG:31256) - export projected coordinates from the device or reproject in QGIS."))
)

;; T for a code of only dashes and blanks ('--------' = no code in a TS06 ASC)
(defun AS4R:dashes-p (s / i ok)
  (setq i 1 ok T)
  (while (and ok (<= i (strlen s))) (if (not (member (substr s i 1) (list "-" " "))) (setq ok nil)) (setq i (1+ i)))
  ok
)

;; 1.0 -> "1.0" like the Python version prints it
(defun AS4R:pyfloat (v / s)
  (setq s (rtos v 2 6))
  (while (and (AS4R:find s ".") (= (substr s (strlen s) 1) "0") (/= (substr s (1- (strlen s)) 1) "."))
    (setq s (substr s 1 (1- (strlen s)))))
  s
)

;; reads a file of any supported format and applies the common rules
(defun AS4R:read (path fmt / lines)
  (setq lines (AS4R:read-lines path))
  (if (not lines)
    (progn (AS4R:reset "?") (AS4R:skip 0 (strcat "could not open or empty: " path)) nil)
    (progn
      (if (= fmt "auto") (setq fmt (AS4R:detect-format lines path)))
      (cond
        ((= fmt "gsi") (AS4R:read-gsi lines *AS4R:CODEMODE*))
        ((= fmt "idx") (AS4R:read-idx lines))
        ((= fmt "sdr33") (AS4R:read-sdr lines))
        ((= fmt "nikon") (AS4R:read-nikon lines))
        ((= fmt "rw5") (AS4R:read-rw5 lines))
        (t (AS4R:read-text lines))
      )
      (AS4R:finish)
      (setq *AS4R:LINES* (length lines))
      T
    )
  )
)

;; 3 decimals; -0.000 (rounding residue) written as 0.000
(defun AS4R:f3 (v / s) (setq s (rtos v 2 3)) (if (= s "-0.000") "0.000" s))

;; writes point_ID,x,y,z,code (header T: with header row) -> rows or nil
(defun AS4R:write (csvfile header / f oldz n)
  (if (setq f (open csvfile "w"))
    (progn
      (setq oldz (getvar "DIMZIN") n 0)
      (if header (write-line "point_ID,x,y,z,code" f))
      (setvar "DIMZIN" 0)                    ;; rtos keeps trailing zeros: 196.170
      (foreach r (reverse *AS4R:RECS*)
        (write-line (strcat (AS4R:clean (nth 0 r)) ","
                            (AS4R:f3 (nth 1 r)) "," (AS4R:f3 (nth 2 r)) "," (AS4R:f3 (nth 3 r)) ","
                            (AS4R:code-out (nth 4 r)))
                    f)
        (setq n (1+ n))
      )
      (setvar "DIMZIN" oldz)
      (close f)
      n
    )
    (progn (princ (strcat "\nCould not write " csvfile)) nil)
  )
)

(defun AS4R:report (path)
  (princ (strcat "\n" (AS4R:basename path) ": " *AS4R:FMT* ", " (itoa *AS4R:LINES*) " line(s)"))
  (princ (strcat "\n  points: " (itoa *AS4R:NPTS*)
                 (if (> *AS4R:NPOLAR* 0) (strcat " (" (itoa *AS4R:NPOLAR*) " computed from angles/distances)") "")))
  (if (> *AS4R:NSTAT* 0) (princ (strcat "\n  station rows: " (itoa *AS4R:NSTAT*))))
  (foreach s (reverse *AS4R:INFO*) (princ (strcat "\n  " s)))
  (if *AS4R:FEET* (princ "\n  values are in feet - written unchanged, not converted to metres"))
  (if (> *AS4R:NSKIP* 0) (princ (strcat "\n  skipped lines: " (itoa *AS4R:NSKIP*))))
  (if *AS4R:WARNS*
    (progn
      (princ "\n  left out / notes:")
      (foreach w (reverse *AS4R:WARNS*) (princ (strcat "\n    line " (itoa (car w)) ": " (cadr w))))
    )
  )
)

;; convert path -> csvfile (with header row, as the desktop program); mode =
;; (not called by the command - the entry point of the LISP == Python test)
;; code-line mode for GSI. Returns the number of rows written (0 = none).
(defun AS4R:convert (path csvfile mode / n)
  (setq *AS4R:CODEMODE* mode n 0)
  (if (AS4R:read path "auto")
    (progn
      (AS4R:report path)
      (if (> (length *AS4R:RECS*) 0) (setq n (AS4R:write csvfile T)))
    )
  )
  n
)

;; code column of the point list: "---" for no code (the empty code of
;; AS4CAD and AS4QGIS)
(defun AS4R:code-out (c)
  (if (= (setq c (AS4R:clean c)) "") "---" c)
)

;; -----------------------------------------------------------------------
;; command AS4RAW
;; -----------------------------------------------------------------------
(defun c:AS4RAW ( / src fmt kw out dst tmp n)
  (setq *AS4:ORIGINNAME* nil)
  (setq src (getfiled "AS4RAW - survey data file" "" "gsi;idx;sdr;raw;rw5;csv;txt;asc" 4))
  (if (not src)
    (princ "\nCancelled.")
    (progn
      (setq fmt (AS4R:detect-format (AS4R:read-lines src) src))
      (cond
        ((= fmt "gsi")
          (initget "Detect Before After Sticky None")
          (if (setq kw (getkword (strcat "\nCode lines (word 41) belong to [Detect/Before/After/Sticky/None] <"
                                         *AS4R:CODEMODE* ">: ")))
            (setq *AS4R:CODEMODE* kw)))
        ((= fmt "text")
          (initget "PENZD PNEZD")
          (if (setq kw (getkword (strcat "\nText without header row: column order [PENZD/PNEZD] <"
                                         *AS4R:ORDER* ">: ")))
            (setq *AS4R:ORDER* kw)))
      )
      (initget "Yes No")
      (if (setq kw (getkword (strcat "\nOnly ArchSurv IDs (0000A00000) and stations [Yes/No] <"
                                     (if *AS4R:AS4ONLY* "Yes" "No") ">: ")))
        (setq *AS4R:AS4ONLY* (= kw "Yes")))
      (AS4R:read src fmt)
      (AS4R:report src)
      (cond
        ((= (length *AS4R:RECS*) 0) (princ "\nNo points with coordinates - nothing to import or save."))
        (t
          (setq out "Save")
          (if AS4:run-import
            (progn
              (if AS4:reimport
                (progn
                  (initget "Import Reimport Save Both")
                  (setq out (getkword "\nOutput [Import/Reimport/Save/Both] <Import>: ")))
                (progn
                  (initget "Import Save Both")
                  (setq out (getkword "\nOutput [Import/Save/Both] <Import>: "))))
              (if (not out) (setq out "Import"))
            )
            (princ "\nAS4CAD.lsp is not loaded - the point list is saved as CSV.")
          )
          (if (member out (list "Save" "Both"))
            (progn
              (setq dst (getfiled "Save ArchSurv point list" (strcat (AS4R:strip-ext src) "_as4.csv") "csv" 1))
              (if (and dst (setq n (AS4R:write dst T)))
                (princ (strcat "\n" (itoa n) " row(s) saved: " dst))
                (setq out nil dst nil)
              )
            )
          )
          (if (= out "Reimport")
            (progn   ;; AS4CAD replaces every object of this survey file
              (setq tmp (strcat (getvar "TEMPPREFIX") "AS4RAW_import.csv"))
              (if (AS4R:write tmp nil) (AS4:reimport tmp src)))
          )
          (if (member out (list "Import" "Both"))
            (progn   ;; import from a file without header row: no skipped line
              ;; originfile (and the place of a NAME_void.csv) is the survey
              ;; file itself, not the temporary list
              (setq tmp (strcat (getvar "TEMPPREFIX") "AS4RAW_import.csv"))
              (if (AS4R:write tmp nil)
                (progn
                  (setq *AS4:ORIGINNAME* src)
                  (if AS4:run-import-undoable (AS4:run-import-undoable tmp) (AS4:run-import tmp))
                  (setq *AS4:ORIGINNAME* nil)))
            )
          )
          (if (not out) (princ "\nNothing saved."))
        )
      )
    )
  )
  (princ)
)

(princ (strcat "\nAS4RAW " *AS4R:VERSION* " loaded - type AS4RAW to convert survey data."))
(princ)
