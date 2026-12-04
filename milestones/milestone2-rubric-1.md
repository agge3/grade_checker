- Program output: 50
	- Inconsistent program output format: max out at -20
		Comments:
		- printTable() output is not formatted like expected output for all 5 test cases. The output MUST closely match the expected output. The details matter.
		
		- Print table to console issue
			Cumulative
			- Print table message issue: 
				Cumulative

				- Missing end of table message: -5
				- Missing start of table message: -5
					- Does not list number of entries in table: -3
					- Duplicate node address is printed: -3
					- Using cout instead of logToFileAndConsole(): -0

			- Bucket label issue:
				Either or

				- Bucket label is not printed at all: -3
					Comment:
					- Missing bucket label before node contents
				- OR: Bucket label is not printed sometimes (like when buckets are empty): -3
					Comment:
					- Every bucket of the hash table must be printed
				- OR: Bucket label is printed for every node in the same bucket: -3
					Comment:
					- Each bucket of the hash table should only print the label once
			- Node content format issue:
				Cumulative

				- Only node key is printed: -3
				- Node contents aren't printed in separate lines: -3





- UML: 20 
	- Submission format issue
		Cumulative deduction

		Comments:
			- Missing UML diagram file

		- Single diagram file: -0 
			Comments
			
			- Please submit class and sequence diagrams as separate files. Future milestones will have deductions.
		- Diagram file not in UML directory: -0 
			Comment: Please submit diagram files in a directory
		- Diagram files don't have clear names:
			Cumulative

			Comment: 

			- Class diagram file name does not contain the word 'class'
			- Class diagram file name does not contain the word 'sequence'

	- Class: 10: max out at -5
		Student get at least 5 points for submitting a valid class diagram no matter deductions.

		Cumulative deduction

		Comments:
			(if diagram file is missing)
			- Missing class diagram files
		

		- Class relationship errors
			Cumulative deduction

			- Incomplete relationship
					- Missing HashNode class: -3
					Comments:
					- Missing HashNode class.

			- Wrong relationship (Not using composition (solid diamond)):
				Either or deduction

				Comments:
					(if student uses line/arrows with diamond)
					- Be careful with using arrows and diamonds on the same line/relationship. That is technically not valid UML.

				- Used aggregation (hollow diamond): -2
					- Comment: nodes and their data structure have a composition relationship. The hash node class cannot meaningfully exist without the hash table.
					
				- Else (using lines or arrows): -4
					Comments
					- Incorrect relationship used. Lines and arrows mean something in class UMLs. The lines used do not represent the data structure-to-node composition relationship
			- Incorrect availability modifiers

				- HashNode data fields are private
					Deduction: -3
					Comments:
					- HashNode properties/attributes are public, not private. 

				- Hash-table multiplicity is incorrect: -0
					Comments:
					- No deduction is assigned for hash-table multiplicity.
				- A missing relationship/arrow label: -0
					Comments:
					- No deduction is assigned when the comment refers only to a missing
						arrow or relationship label.

			- Handwriting is difficult to read or substantially reduces diagram
				legibility: -3

	- Sequence: 10: max out at -5
		Student get at least 5 points for submitting a valid sequence diagram no matter deductions.

		Cumulative deduction

		Comments:
			(if diagram file is missing)
			- Missing sequence diagram file(s)

		- Activation bar issues:
			Either or

			- Missing activation bars: -3
				Comments
				- Missing activation bars. How do you know which class/entity is actively executing?
			- Else: bars used incorrectly: -1
				Comments
				- Activation bar is not used correctly. The bar represents when the class/entity is actively executing
		- No Return Message: -2
			Comments:
			- No return messages: are you sure the objects aren't returning anything back after being called?

		- Not enough details in diagram: -4
			Comments:
				- Diagram not detailed enough. The diagram should show multiple unique method calls. You could do a diagram that represents a test case or an example usage of the data structure, etc.

		- Missing HashNode in a sequence diagram: -3
			Comments:
			- The sequence diagram should include the HashNode when the node is part
				 of the interaction being illustrated.
