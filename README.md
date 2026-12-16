# ShelfHelp

Created for DATA 440, ShelfHelp is a web app that allows users to compare their Goodreads reading history with book popularity data from the Seattle Public Library. With ShelfHelp, users can explore library checkout trends, compare their own reading preferences to what's popular, and discover new books based on the books they have read.

## Features

- **Database Insights:** Lets users explore trends in Seattle Public Library book checkouts and popular titles.
- **Book Taste Comparison:** Lets users compare their Goodreads reading history against the library's monthly top 20 most popular books.
- **Book Recommendations:** Generates personalized book recommendations based on a user's positively rated Goodreads books, with the ability to filter recommendations by subject.

## Getting Started

### Exporting Your Goodreads library
1. If you do not already have one, create an account on goodreads.com and rate some books
2. Navigate to the tab that says "My Books"
3. Scroll down and click "Import and export" in the left menu
4. Click on "Export Library" to download the file as a csv

### Running the Application

1. Clone or download this repository
2. Open a terminal and navigate to the repository
2. Run: uv sync
3. Run: uv run app.py
4. Open the local web address displayed in your terminal
5. Upload your Goodreads library export in the box provided to get personalized comparisons and recommendations

## Data Sources

- Goodreads. Personal Goodreads Data Export. 
- Seattle Public Library. “Checkouts by Title.” Seattle Open Data, 06 September, 2026 Update. https://data.seattle.gov/Community-and-Culture/Checkouts-by-Title/tmmm-ytt6/about_data

## Authors

Sierra Campbell, Gillian Dewsbury
